package updater

import (
	"bufio"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"

	"github.com/tekzel/LanPulse/windows/internal/version"
)

const DefaultReleaseAPIURL = "https://api.github.com/repos/tekzel/LanPulse/releases/latest"

// UpdateInfo describes an available Windows release binary and its checksum manifest.
type UpdateInfo struct {
	Current      string `json:"current"`
	Latest       string `json:"latest"`
	ReleaseURL   string `json:"release_url"`
	AssetName    string `json:"asset_name"`
	AssetURL     string `json:"asset_url"`
	ChecksumsURL string `json:"checksums_url"`
}

// CheckResult is the outcome of a GitHub Releases update check.
type CheckResult struct {
	Status  string      // "update_available" | "up_to_date" | "offline" | "disabled"
	Info    *UpdateInfo
	Message string
}

// CheckOptions configures an update check.
type CheckOptions struct {
	CurrentVersion string
	Arch           string
	APIURL         string
	RespectEnv     bool
}

// ParseVersion parses a semantic version string (e.g. "v0.5.7", "1.0.0-rc1") into numeric components.
func ParseVersion(v string) []int {
	cleaned := strings.TrimSpace(v)
	cleaned = strings.TrimLeft(cleaned, "vV")
	var parts []int
	for _, seg := range strings.Split(cleaned, ".") {
		seg = strings.TrimSpace(seg)
		numStr := ""
		for _, r := range seg {
			if r >= '0' && r <= '9' {
				numStr += string(r)
			} else {
				break
			}
		}
		if numStr == "" {
			break
		}
		n, err := strconv.Atoi(numStr)
		if err != nil {
			break
		}
		parts = append(parts, n)
	}
	if len(parts) == 0 {
		return []int{0}
	}
	return parts
}

// IsNewerVersion reports whether remote is strictly greater than local.
func IsNewerVersion(remote, local string) bool {
	rParts := ParseVersion(remote)
	lParts := ParseVersion(local)
	width := len(rParts)
	if len(lParts) > width {
		width = len(lParts)
	}
	for i := 0; i < width; i++ {
		rv, lv := 0, 0
		if i < len(rParts) {
			rv = rParts[i]
		}
		if i < len(lParts) {
			lv = lParts[i]
		}
		if rv != lv {
			return rv > lv
		}
	}
	return false
}

// AssetNameForArch returns the GitHub Release filename for a Windows architecture.
func AssetNameForArch(goarch string) string {
	switch strings.ToLower(strings.TrimSpace(goarch)) {
	case "arm64":
		return "lanpulse-windows-arm64.exe"
	default:
		return "lanpulse-windows-amd64.exe"
	}
}

// ParseSHA256Sums parses GNU coreutils / sha256sum formatted checksum files.
func ParseSHA256Sums(content string) map[string]string {
	out := make(map[string]string)
	scanner := bufio.NewScanner(strings.NewReader(content))
	for scanner.Scan() {
		line := strings.TrimSpace(scanner.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) < 2 {
			continue
		}
		sum := strings.ToLower(strings.TrimSpace(fields[0]))
		name := strings.TrimPrefix(strings.TrimSpace(fields[1]), "*")
		name = filepath.Base(name)
		if len(sum) == 64 && name != "" {
			out[name] = sum
		}
	}
	return out
}

type githubRelease struct {
	TagName string `json:"tag_name"`
	HTMLURL string `json:"html_url"`
	Assets  []struct {
		Name               string `json:"name"`
		BrowserDownloadURL string `json:"browser_download_url"`
	} `json:"assets"`
}

func isUpdateCheckDisabledByEnv() bool {
	v := strings.ToLower(strings.TrimSpace(os.Getenv("LANPULSE_NO_UPDATE_CHECK")))
	return v == "1" || v == "true" || v == "yes"
}

// CheckForUpdate queries GitHub Releases for a newer Windows binary matching this architecture.
func CheckForUpdate(ctx context.Context, client *http.Client, opts CheckOptions) CheckResult {
	localVer := strings.TrimSpace(opts.CurrentVersion)
	if localVer == "" {
		localVer = version.Version
	}
	if opts.RespectEnv && isUpdateCheckDisabledByEnv() {
		return CheckResult{
			Status:  "disabled",
			Message: "Update checks are disabled via LANPULSE_NO_UPDATE_CHECK.",
		}
	}
	arch := strings.TrimSpace(opts.Arch)
	if arch == "" {
		arch = runtime.GOARCH
	}
	apiURL := strings.TrimSpace(opts.APIURL)
	if apiURL == "" {
		apiURL = DefaultReleaseAPIURL
	}
	if client == nil {
		client = &http.Client{Timeout: 8 * time.Second}
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodGet, apiURL, nil)
	if err != nil {
		return CheckResult{Status: "offline", Message: fmt.Sprintf("Invalid update URL: %v", err)}
	}
	req.Header.Set("User-Agent", fmt.Sprintf("%s-Windows/%s (+%s)", version.AppName, localVer, version.RepoURL))
	req.Header.Set("Accept", "application/vnd.github+json")

	resp, err := client.Do(req)
	if err != nil {
		return CheckResult{Status: "offline", Message: fmt.Sprintf("Could not check for updates: %v", err)}
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusNotFound {
		return CheckResult{
			Status:  "up_to_date",
			Message: fmt.Sprintf("%s v%s is up to date (no Windows releases published yet).", version.AppName, localVer),
		}
	}
	if resp.StatusCode != http.StatusOK {
		return CheckResult{
			Status:  "offline",
			Message: fmt.Sprintf("GitHub update check returned HTTP %d.", resp.StatusCode),
		}
	}

	var rel githubRelease
	if err := json.NewDecoder(io.LimitReader(resp.Body, 512*1024)).Decode(&rel); err != nil {
		return CheckResult{Status: "offline", Message: fmt.Sprintf("Invalid release metadata: %v", err)}
	}

	latest := strings.TrimLeft(strings.TrimSpace(rel.TagName), "vV")
	if latest == "" || !IsNewerVersion(latest, localVer) {
		return CheckResult{
			Status:  "up_to_date",
			Message: fmt.Sprintf("%s v%s is up to date.", version.AppName, localVer),
		}
	}

	wantAsset := AssetNameForArch(arch)
	var assetURL, sumsURL string
	for _, a := range rel.Assets {
		switch a.Name {
		case wantAsset:
			assetURL = a.BrowserDownloadURL
		case "SHA256SUMS.txt":
			sumsURL = a.BrowserDownloadURL
		}
	}
	if assetURL == "" || sumsURL == "" {
		return CheckResult{
			Status:  "up_to_date",
			Message: fmt.Sprintf("%s v%s is up to date (no %s release asset for v%s yet).", version.AppName, localVer, wantAsset, latest),
		}
	}

	relURL := rel.HTMLURL
	if relURL == "" {
		relURL = version.RepoURL + "/releases/latest"
	}

	return CheckResult{
		Status: "update_available",
		Info: &UpdateInfo{
			Current:      localVer,
			Latest:       latest,
			ReleaseURL:   relURL,
			AssetName:    wantAsset,
			AssetURL:     assetURL,
			ChecksumsURL: sumsURL,
		},
		Message: fmt.Sprintf("%s v%s is available (current: v%s).", version.AppName, latest, localVer),
	}
}

// DownloadAndVerify downloads the release binary and SHA256SUMS.txt into destDir,
// strictly verifying the SHA-256 digest and cleaning up on any mismatch.
func DownloadAndVerify(
	ctx context.Context,
	client *http.Client,
	info UpdateInfo,
	destDir string,
	onProgress func(downloaded, total int64),
) (string, error) {
	if info.AssetURL == "" || info.ChecksumsURL == "" || info.AssetName == "" {
		return "", errors.New("incomplete update asset metadata")
	}
	if client == nil {
		client = &http.Client{Timeout: 2 * time.Minute}
	}
	if err := os.MkdirAll(destDir, 0o700); err != nil {
		return "", err
	}

	// 1. Fetch and parse SHA256SUMS.txt
	sumReq, err := http.NewRequestWithContext(ctx, http.MethodGet, info.ChecksumsURL, nil)
	if err != nil {
		return "", err
	}
	sumReq.Header.Set("User-Agent", fmt.Sprintf("%s-Windows/%s", version.AppName, info.Current))
	sumResp, err := client.Do(sumReq)
	if err != nil {
		return "", fmt.Errorf("download checksums: %w", err)
	}
	defer sumResp.Body.Close()
	if sumResp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("download checksums returned HTTP %d", sumResp.StatusCode)
	}
	sumBody, err := io.ReadAll(io.LimitReader(sumResp.Body, 256*1024))
	if err != nil {
		return "", err
	}
	sums := ParseSHA256Sums(string(sumBody))
	expectedHex, ok := sums[filepath.Base(info.AssetName)]
	if !ok {
		return "", fmt.Errorf("SHA256SUMS.txt does not contain checksum for %s", info.AssetName)
	}

	// 2. Download binary while computing SHA-256
	binReq, err := http.NewRequestWithContext(ctx, http.MethodGet, info.AssetURL, nil)
	if err != nil {
		return "", err
	}
	binReq.Header.Set("User-Agent", fmt.Sprintf("%s-Windows/%s", version.AppName, info.Current))
	binResp, err := client.Do(binReq)
	if err != nil {
		return "", fmt.Errorf("download update binary: %w", err)
	}
	defer binResp.Body.Close()
	if binResp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("download update binary returned HTTP %d", binResp.StatusCode)
	}

	stagedPath := filepath.Join(destDir, filepath.Base(info.AssetName))
	outFile, err := os.OpenFile(stagedPath, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o700)
	if err != nil {
		return "", err
	}
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(stagedPath)
		}
	}()

	hasher := sha256.New()
	total := binResp.ContentLength
	var downloaded int64
	buf := make([]byte, 32*1024)
	for {
		n, rErr := binResp.Body.Read(buf)
		if n > 0 {
			if _, wErr := outFile.Write(buf[:n]); wErr != nil {
				_ = outFile.Close()
				return "", wErr
			}
			_, _ = hasher.Write(buf[:n])
			downloaded += int64(n)
			if onProgress != nil {
				onProgress(downloaded, total)
			}
		}
		if rErr == io.EOF {
			break
		}
		if rErr != nil {
			_ = outFile.Close()
			return "", rErr
		}
	}
	if err := outFile.Close(); err != nil {
		return "", err
	}

	actualHex := hex.EncodeToString(hasher.Sum(nil))
	if actualHex != expectedHex {
		return "", fmt.Errorf("SHA-256 mismatch for %s: got %s, expected %s", info.AssetName, actualHex, expectedHex)
	}

	cleanup = false
	return stagedPath, nil
}

// ApplyStagedBinary stops the service, atomically swaps targetPath with stagedPath (backing up to .old),
// and restarts the service — automatically rolling back to .old if copying or starting fails.
func ApplyStagedBinary(
	stagedPath string,
	targetPath string,
	stopService func() error,
	startService func() error,
) error {
	if _, err := os.Stat(stagedPath); err != nil {
		return fmt.Errorf("staged binary missing: %w", err)
	}

	if stopService != nil {
		if err := stopService(); err != nil {
			return fmt.Errorf("stop service: %w", err)
		}
	}

	backupPath := targetPath + ".old"
	_ = os.Remove(backupPath)

	hadOriginal := false
	if _, err := os.Stat(targetPath); err == nil {
		var renameErr error
		for attempt := 0; attempt < 5; attempt++ {
			if renameErr = os.Rename(targetPath, backupPath); renameErr == nil {
				break
			}
			time.Sleep(250 * time.Millisecond)
		}
		if renameErr != nil {
			if startService != nil {
				_ = startService()
			}
			return fmt.Errorf("backup existing binary: %w", renameErr)
		}
		hadOriginal = true
	}

	rollback := func(cause error) error {
		_ = os.Remove(targetPath)
		if hadOriginal {
			_ = os.Rename(backupPath, targetPath)
		}
		if startService != nil {
			_ = startService()
		}
		return cause
	}

	if err := copyFile(stagedPath, targetPath); err != nil {
		return rollback(fmt.Errorf("install new binary: %w", err))
	}

	if startService != nil {
		if err := startService(); err != nil {
			return rollback(fmt.Errorf("start service with new binary: %w", err))
		}
	}

	if hadOriginal {
		_ = os.Remove(backupPath)
	}
	return nil
}

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()

	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	out, err := os.OpenFile(dst, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o755)
	if err != nil {
		return err
	}
	if _, err := io.Copy(out, in); err != nil {
		_ = out.Close()
		return err
	}
	if err := out.Sync(); err != nil {
		_ = out.Close()
		return err
	}
	return out.Close()
}
