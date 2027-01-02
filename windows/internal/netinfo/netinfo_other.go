//go:build !windows

package netinfo

import (
	"os"
	"strings"
)

func getShortHostname() string {
	h, err := os.Hostname()
	if err != nil || strings.TrimSpace(h) == "" {
		return "dev-host"
	}
	return strings.Split(h, ".")[0]
}

func getMachineID(hostname, primaryMAC string) string {
	return hashPeerID(hostname + ":" + primaryMAC)
}

func getOSPrettyName() string {
	return "Windows (dev)"
}

func getUptimeSeconds() int64 {
	return 0
}

func getNetworkInterfaces() []NetInterface {
	return nil
}

func getAllPhysicalMACs(_ []NetInterface) []string {
	return nil
}

func detectLocalServices() []string {
	return nil
}
