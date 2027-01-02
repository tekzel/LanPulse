package ui

import "testing"

func TestRenderTrayIconRGBA(t *testing.T) {
	const size = 64
	normal := RenderTrayIconRGBA(size, false)
	if len(normal) != size*size*4 {
		t.Fatalf("expected %d bytes, got %d", size*size*4, len(normal))
	}

	// Corner pixel (0,0) must be transparent
	if normal[3] != 0 {
		t.Fatalf("expected transparent corner pixel, got alpha=%d", normal[3])
	}

	// Interior slate background pixel near (16, 16) should match #0f172a (15, 23, 42)
	off := (16*size + 16) * 4
	if normal[off+3] < 240 || normal[off] > 30 || normal[off+2] < 30 {
		t.Fatalf("expected dark slate interior at (16,16), got rgba=(%d,%d,%d,%d)",
			normal[off], normal[off+1], normal[off+2], normal[off+3])
	}

	// Cyan pulse pixel near (28, 18) should have strong cyan/blue components (#38bdf8 = 56, 189, 248)
	hasCyan := false
	for y := 15; y <= 22; y++ {
		for x := 25; x <= 31; x++ {
			i := (y*size + x) * 4
			if normal[i+3] > 200 && normal[i+1] > 150 && normal[i+2] > 200 {
				hasCyan = true
			}
		}
	}
	if !hasCyan {
		t.Fatal("expected cyan pulse waveform pixels near (28,18)")
	}

	// Amber dot (#f59e0b = 245, 158, 11) near (51, 13) must be absent in normal icon and present in sleepingSoon icon
	hasAmber := func(buf []byte) bool {
		for y := 8; y <= 18; y++ {
			for x := 46; x <= 56; x++ {
				i := (y*size + x) * 4
				if buf[i+3] > 200 && buf[i] > 210 && buf[i+1] > 120 && buf[i+2] < 40 {
					return true
				}
			}
		}
		return false
	}
	if hasAmber(normal) {
		t.Fatal("normal icon must not contain amber sleeping_soon dot")
	}

	urgent := RenderTrayIconRGBA(size, true)
	if !hasAmber(urgent) {
		t.Fatal("sleeping_soon icon must contain amber dot near top-right corner")
	}
}
