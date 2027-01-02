package updater

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestSemVerComparison(t *testing.T) {
	if !IsNewerVersion("v0.5.8", "0.5.7") {
		t.Fatal("expected v0.5.8 > 0.5.7")
	}
	if !IsNewerVersion("0.6.0", "0.5.9") {
		t.Fatal("expected 0.6.0 > 0.5.9")
	}
	if IsNewerVersion("v0.5.7", "0.5.7") {
		t.Fatal("expected v0.5.7 == 0.5.7 (not newer)")
	}
	if IsNewerVersion("0.5.6", "0.5.7") {
		t.Fatal("expected 0.5.6 not newer than 0.5.7")
	}
	if !IsNewerVersion("1.0.0-rc1", "0.9.9") {
		t.Fatal("expected 1.0.0-rc1 > 0.9.9")
	}
}

func TestCheckForUpdateScenarios(t *testing.T) {
	t.Run("newer release with matching arch asset", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_ = json.NewEncoder(w).Encode(map[string]any{
				"tag_name": "v0.6.0",
				"html_url": "https://github.com/tekzel/LanPulse/releases/tag/v0.6.0",
				"assets": []map[string]any{
					{"name": "lanpulse-windows-amd64.exe", "browser_download_url": "https://example.invalid/amd64.exe"},
					{"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
				},
			})
		}))
		defer srv.Close()

		res := CheckForUpdate(context.Background(), srv.Client(), CheckOptions{
			CurrentVersion: "0.5.7",
			Arch:           "amd64",
			APIURL:         srv.URL,
		})
		if res.Status != "update_available" || res.Info == nil {
			t.Fatalf("expected update_available, got %+v", res)
		}
		if res.Info.Latest != "0.6.0" || res.Info.AssetName != "lanpulse-windows-amd64.exe" {
			t.Fatalf("unexpected UpdateInfo: %+v", res.Info)
		}
	})

	t.Run("newer release missing Windows asset is graceful", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_ = json.NewEncoder(w).Encode(map[string]any{
				"tag_name": "v0.6.0",
				"html_url": "https://github.com/tekzel/LanPulse/releases/tag/v0.6.0",
				"assets":   []map[string]any{},
			})
		}))
		defer srv.Close()

		res := CheckForUpdate(context.Background(), srv.Client(), CheckOptions{
			CurrentVersion: "0.5.7",
			Arch:           "amd64",
			APIURL:         srv.URL,
		})
		if res.Status != "up_to_date" {
			t.Fatalf("expected graceful up_to_date when no Windows asset exists, got %+v", res)
		}
	})

	t.Run("404 no releases published yet is graceful", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			w.WriteHeader(http.StatusNotFound)
		}))
		defer srv.Close()

		res := CheckForUpdate(context.Background(), srv.Client(), CheckOptions{
			CurrentVersion: "0.5.7",
			Arch:           "amd64",
			APIURL:         srv.URL,
		})
		if res.Status != "up_to_date" {
			t.Fatalf("expected graceful up_to_date on 404, got %+v", res)
		}
	})

	t.Run("env disable respected when RespectEnv is true", func(t *testing.T) {
		t.Setenv("LANPULSE_NO_UPDATE_CHECK", "1")
		res := CheckForUpdate(context.Background(), nil, CheckOptions{
			CurrentVersion: "0.5.7",
			RespectEnv:     true,
		})
		if res.Status != "disabled" {
			t.Fatalf("expected disabled, got %+v", res)
		}
	})
}

func TestDownloadAndVerifyChecksum(t *testing.T) {
	goodBytes := []byte("MZ-fake-windows-binary-payload-v0.6.0")
	sum := sha256.Sum256(goodBytes)
	goodHex := hex.EncodeToString(sum[:])

	var serveBadChecksum bool
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/bin":
			_, _ = w.Write(goodBytes)
		case "/sums":
			if serveBadChecksum {
				_, _ = fmt.Fprintf(w, "0000000000000000000000000000000000000000000000000000000000000000  lanpulse-windows-amd64.exe\n")
			} else {
				_, _ = fmt.Fprintf(w, "%s  lanpulse-windows-amd64.exe\n", goodHex)
			}
		default:
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer srv.Close()

	info := UpdateInfo{
		Current:      "0.5.7",
		Latest:       "0.6.0",
		AssetName:    "lanpulse-windows-amd64.exe",
		AssetURL:     srv.URL + "/bin",
		ChecksumsURL: srv.URL + "/sums",
	}

	destDir := t.TempDir()
	staged, err := DownloadAndVerify(context.Background(), srv.Client(), info, destDir, nil)
	if err != nil {
		t.Fatalf("DownloadAndVerify valid failed: %v", err)
	}
	gotBytes, err := os.ReadFile(staged)
	if err != nil || string(gotBytes) != string(goodBytes) {
		t.Fatalf("staged binary mismatch: err=%v len=%d", err, len(gotBytes))
	}

	// Tampered checksum must fail and leave no corrupt staged file
	serveBadChecksum = true
	badDir := t.TempDir()
	if _, err := DownloadAndVerify(context.Background(), srv.Client(), info, badDir, nil); err == nil {
		t.Fatal("expected checksum mismatch error")
	}
	entries, _ := os.ReadDir(badDir)
	if len(entries) != 0 {
		t.Fatalf("expected corrupt staged file cleaned up, found %v", entries)
	}
}

func TestApplyStagedBinaryAndRollback(t *testing.T) {
	dir := t.TempDir()
	target := filepath.Join(dir, "lanpulse.exe")
	staged := filepath.Join(dir, "staged.exe")

	_ = os.WriteFile(target, []byte("OLD-BINARY"), 0o755)
	_ = os.WriteFile(staged, []byte("NEW-BINARY"), 0o755)

	// 1. Successful swap
	stopped, started := false, false
	err := ApplyStagedBinary(staged, target,
		func() error { stopped = true; return nil },
		func() error { started = true; return nil },
	)
	if err != nil {
		t.Fatalf("ApplyStagedBinary failed: %v", err)
	}
	if !stopped || !started {
		t.Fatalf("expected service stop+start, got stopped=%v started=%v", stopped, started)
	}
	got, _ := os.ReadFile(target)
	if string(got) != "NEW-BINARY" {
		t.Fatalf("target content = %q, want NEW-BINARY", string(got))
	}

	// 2. Failed start triggers automatic rollback to previous binary
	staged2 := filepath.Join(dir, "staged2.exe")
	_ = os.WriteFile(staged2, []byte("BROKEN-BINARY"), 0o755)
	startCalls := 0
	err = ApplyStagedBinary(staged2, target,
		func() error { return nil },
		func() error {
			startCalls++
			if startCalls == 1 {
				return errors.New("service failed to start")
			}
			return nil
		},
	)
	if err == nil {
		t.Fatal("expected error when new binary fails to start service")
	}
	gotAfterRollback, _ := os.ReadFile(target)
	if string(gotAfterRollback) != "NEW-BINARY" {
		t.Fatalf("expected rollback to NEW-BINARY, got %q", string(gotAfterRollback))
	}
	if startCalls != 2 {
		t.Fatalf("expected service restart after rollback (2 start calls), got %d", startCalls)
	}
}
