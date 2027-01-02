//go:build windows

package ipc

import (
	"errors"
	"fmt"
	"io"
	"log"
	"sync"
	"sync/atomic"
	"time"
	"unsafe"

	"github.com/tekzel/LanPulse/windows/internal/agent"
	"golang.org/x/sys/windows"
)

const (
	pipeRejectRemoteClients = 0x00000008
	pipeUnlimitedInstances  = 255
	pipeBufferSize          = 65536
	pipeSDDL                = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;AU)"
)

var (
	modKernel32       = windows.NewLazySystemDLL("kernel32.dll")
	procWaitNamedPipe = modKernel32.NewProc("WaitNamedPipeW")
)

// overlappedPipe wraps a FILE_FLAG_OVERLAPPED Windows Named Pipe handle so concurrent
// Read and Write calls never deadlock each other and Close unblocks pending I/O cleanly.
type overlappedPipe struct {
	handle windows.Handle
	closed atomic.Bool
}

func (p *overlappedPipe) Read(buf []byte) (int, error) {
	if p.closed.Load() {
		return 0, io.EOF
	}
	ev, err := windows.CreateEvent(nil, 1, 0, nil)
	if err != nil {
		return 0, err
	}
	defer windows.CloseHandle(ev)

	var ov windows.Overlapped
	ov.HEvent = ev
	var done uint32
	err = windows.ReadFile(p.handle, buf, &done, &ov)
	if err == windows.ERROR_IO_PENDING {
		err = windows.GetOverlappedResult(p.handle, &ov, &done, true)
	}
	if err != nil {
		if err == windows.ERROR_BROKEN_PIPE || err == windows.ERROR_PIPE_NOT_CONNECTED || err == windows.ERROR_OPERATION_ABORTED {
			return int(done), io.EOF
		}
		return int(done), err
	}
	if done == 0 {
		return 0, io.EOF
	}
	return int(done), nil
}

func (p *overlappedPipe) Write(buf []byte) (int, error) {
	if p.closed.Load() {
		return 0, io.ErrClosedPipe
	}
	ev, err := windows.CreateEvent(nil, 1, 0, nil)
	if err != nil {
		return 0, err
	}
	defer windows.CloseHandle(ev)

	var ov windows.Overlapped
	ov.HEvent = ev
	var done uint32
	err = windows.WriteFile(p.handle, buf, &done, &ov)
	if err == windows.ERROR_IO_PENDING {
		err = windows.GetOverlappedResult(p.handle, &ov, &done, true)
	}
	if err != nil {
		return int(done), err
	}
	return int(done), nil
}

func (p *overlappedPipe) Close() error {
	if p.closed.Swap(true) {
		return nil
	}
	_ = windows.CancelIoEx(p.handle, nil)
	return windows.CloseHandle(p.handle)
}

func createPipeInstance(pipeName string) (windows.Handle, error) {
	namePtr, err := windows.UTF16PtrFromString(pipeName)
	if err != nil {
		return windows.InvalidHandle, err
	}
	sd, err := windows.SecurityDescriptorFromString(pipeSDDL)
	if err != nil {
		return windows.InvalidHandle, fmt.Errorf("SecurityDescriptorFromString: %w", err)
	}
	sa := windows.SecurityAttributes{
		Length:             uint32(unsafe.Sizeof(windows.SecurityAttributes{})),
		SecurityDescriptor: sd,
		InheritHandle:      0,
	}
	h, err := windows.CreateNamedPipe(
		namePtr,
		windows.PIPE_ACCESS_DUPLEX|windows.FILE_FLAG_OVERLAPPED,
		windows.PIPE_TYPE_BYTE|windows.PIPE_READMODE_BYTE|windows.PIPE_WAIT|pipeRejectRemoteClients,
		pipeUnlimitedInstances,
		pipeBufferSize,
		pipeBufferSize,
		0,
		&sa,
	)
	if err != nil {
		return windows.InvalidHandle, err
	}
	return h, nil
}

func waitForConnect(h windows.Handle, stopCh <-chan struct{}) error {
	ev, err := windows.CreateEvent(nil, 1, 0, nil)
	if err != nil {
		return err
	}
	defer windows.CloseHandle(ev)

	var ov windows.Overlapped
	ov.HEvent = ev
	err = windows.ConnectNamedPipe(h, &ov)
	if err == nil || err == windows.ERROR_PIPE_CONNECTED {
		return nil
	}
	if err != windows.ERROR_IO_PENDING {
		return err
	}

	// Poll wait handle with short timeout so stopCh terminates cleanly
	for {
		select {
		case <-stopCh:
			_ = windows.CancelIoEx(h, &ov)
			return errors.New("server stopped")
		default:
		}
		res, wErr := windows.WaitForSingleObject(ev, 200)
		if wErr != nil {
			return wErr
		}
		if res == windows.WAIT_OBJECT_0 {
			var transferred uint32
			return windows.GetOverlappedResult(h, &ov, &transferred, false)
		}
	}
}

func dialPipe(pipeName string) (io.ReadWriteCloser, error) {
	namePtr, err := windows.UTF16PtrFromString(pipeName)
	if err != nil {
		return nil, err
	}
	for attempt := 0; attempt < 3; attempt++ {
		h, err := windows.CreateFile(
			namePtr,
			windows.GENERIC_READ|windows.GENERIC_WRITE,
			0,
			nil,
			windows.OPEN_EXISTING,
			windows.FILE_FLAG_OVERLAPPED,
			0,
		)
		if err == nil {
			return &overlappedPipe{handle: h}, nil
		}
		if err == windows.ERROR_PIPE_BUSY {
			_, _, _ = procWaitNamedPipe.Call(uintptr(unsafe.Pointer(namePtr)), 1500)
			continue
		}
		return nil, err
	}
	return nil, errors.New("named pipe busy")
}

// Server listens on \\.\pipe\LanPulseClient and dispatches clients to Hub.
type Server struct {
	pipeName string
	hub      *Hub
	stopOnce sync.Once
	stopCh   chan struct{}
	wg       sync.WaitGroup
}

// NewServer creates a Named Pipe IPC Server backed by ag.
func NewServer(ag *agent.Agent) *Server {
	return &Server{
		pipeName: PipeName,
		hub:      NewHub(ag),
		stopCh:   make(chan struct{}),
	}
}

// Start launches the Named Pipe accept loop.
func (s *Server) Start() error {
	// Pre-create first instance to validate pipe creation synchronously
	firstHandle, err := createPipeInstance(s.pipeName)
	if err != nil {
		return fmt.Errorf("create named pipe %s: %w", s.pipeName, err)
	}
	s.wg.Add(1)
	go s.acceptLoop(firstHandle)
	return nil
}

func (s *Server) acceptLoop(nextHandle windows.Handle) {
	defer s.wg.Done()
	h := nextHandle
	for {
		if h == windows.InvalidHandle {
			var err error
			h, err = createPipeInstance(s.pipeName)
			if err != nil {
				select {
				case <-s.stopCh:
					return
				case <-time.After(250 * time.Millisecond):
					continue
				}
			}
		}

		if err := waitForConnect(h, s.stopCh); err != nil {
			_ = windows.CloseHandle(h)
			h = windows.InvalidHandle
			select {
			case <-s.stopCh:
				return
			default:
				log.Printf("LanPulse IPC accept warning: %v", err)
				continue
			}
		}

		conn := &overlappedPipe{handle: h}
		h = windows.InvalidHandle
		go s.hub.HandleConn(conn)
	}
}

// BroadcastSnapshot pushes a snapshot to all subscribed clients.
func (s *Server) BroadcastSnapshot(snap agent.Snapshot) {
	s.hub.BroadcastSnapshot(snap)
}

// Stop terminates the accept loop and closes all connected clients.
func (s *Server) Stop() {
	s.stopOnce.Do(func() {
		close(s.stopCh)
		s.hub.Close()
		s.wg.Wait()
	})
}
