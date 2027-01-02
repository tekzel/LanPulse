//go:build windows

package main

import (
	"os"

	"golang.org/x/sys/windows"
)

var (
	modKernel32       = windows.NewLazySystemDLL("kernel32.dll")
	procAttachConsole = modKernel32.NewProc("AttachConsole")
)

const attachParentProcess = ^uintptr(0) // (DWORD)-1

func isStreamRedirected(stdHandle uint32) bool {
	h, err := windows.GetStdHandle(stdHandle)
	if err != nil || h == 0 || h == windows.InvalidHandle {
		return false
	}
	ft, err := windows.GetFileType(h)
	if err != nil {
		return false
	}
	return ft == windows.FILE_TYPE_PIPE || ft == windows.FILE_TYPE_DISK
}

// attachParentConsole reattaches only unredirected standard streams to the calling console
// when built with -H=windowsgui, preserving piped stdin/stdout/stderr redirections.
func attachParentConsole() {
	outRedir := isStreamRedirected(windows.STD_OUTPUT_HANDLE)
	errRedir := isStreamRedirected(windows.STD_ERROR_HANDLE)
	inRedir := isStreamRedirected(windows.STD_INPUT_HANDLE)

	if outRedir && errRedir && inRedir {
		return
	}
	r, _, _ := procAttachConsole.Call(attachParentProcess)
	if r == 0 {
		return
	}
	if !outRedir || !errRedir {
		if out, err := os.OpenFile("CONOUT$", os.O_WRONLY, 0); err == nil {
			if !outRedir {
				os.Stdout = out
			}
			if !errRedir {
				os.Stderr = out
			}
		}
	}
	if !inRedir {
		if in, err := os.OpenFile("CONIN$", os.O_RDONLY, 0); err == nil {
			os.Stdin = in
		}
	}
}
