package protocol

import (
	"crypto/pbkdf2"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"errors"
	"strings"
)

const (
	KeyDerivationSalt       = "LanPulse-Cluster-Key-v1"
	KeyDerivationIterations = 200_000
	KeyDerivationLength     = 32
)

// DeriveSecretFromPassword deterministically derives the exact same 256-bit
// URL-safe base64 cluster key as Linux LanPulse's derive_secret_from_password().
func DeriveSecretFromPassword(password string) (string, error) {
	cleaned := strings.TrimSpace(password)
	if cleaned == "" {
		return "", errors.New("pairing password cannot be empty")
	}
	dk, err := pbkdf2.Key(
		sha256.New,
		cleaned,
		[]byte(KeyDerivationSalt),
		KeyDerivationIterations,
		KeyDerivationLength,
	)
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(dk), nil
}

// GenerateSecret generates a cryptographically random 32-byte URL-safe cluster secret.
func GenerateSecret() (string, error) {
	buf := make([]byte, KeyDerivationLength)
	if _, err := rand.Read(buf); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(buf), nil
}
