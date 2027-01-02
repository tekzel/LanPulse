//go:build !windows

package ipc

import (
	"errors"
	"io"

	"github.com/tekzel/LanPulse/windows/internal/agent"
)

func dialPipe(_ string) (io.ReadWriteCloser, error) {
	return nil, errors.New("Windows named pipe IPC is only supported on Windows")
}

type Server struct {
	hub *Hub
}

func NewServer(ag *agent.Agent) *Server {
	return &Server{hub: NewHub(ag)}
}

func (s *Server) Start() error {
	return nil
}

func (s *Server) BroadcastSnapshot(snap agent.Snapshot) {
	s.hub.BroadcastSnapshot(snap)
}

func (s *Server) Stop() {
	s.hub.Close()
}
