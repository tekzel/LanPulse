package main

import (
	"bytes"
	"encoding/binary"
	"testing"
)

func TestEncodeICOProducesValidMultiResolutionIcon(t *testing.T) {
	sizes := []int{16, 32, 48, 256}
	data, err := EncodeICO(sizes)
	if err != nil {
		t.Fatalf("EncodeICO failed: %v", err)
	}
	if len(data) < 6+16*len(sizes) {
		t.Fatalf("ICO too small: %d bytes", len(data))
	}

	// ICONDIR header: reserved=0, type=1, count=4
	if got := binary.LittleEndian.Uint16(data[0:2]); got != 0 {
		t.Fatalf("reserved = %d, want 0", got)
	}
	if got := binary.LittleEndian.Uint16(data[2:4]); got != 1 {
		t.Fatalf("type = %d, want 1", got)
	}
	if got := binary.LittleEndian.Uint16(data[4:6]); got != uint16(len(sizes)) {
		t.Fatalf("count = %d, want %d", got, len(sizes))
	}

	pngSig := []byte{0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n'}
	for i, sz := range sizes {
		off := 6 + i*16
		w := int(data[off])
		h := int(data[off+1])
		wantByte := sz
		if sz == 256 {
			wantByte = 0
		}
		if w != wantByte || h != wantByte {
			t.Fatalf("entry %d dims = (%d,%d), want (%d,%d)", i, w, h, wantByte, wantByte)
		}
		bitCount := binary.LittleEndian.Uint16(data[off+6 : off+8])
		if bitCount != 32 {
			t.Fatalf("entry %d bitCount = %d, want 32", i, bitCount)
		}
		imgSize := binary.LittleEndian.Uint32(data[off+8 : off+12])
		imgOffset := binary.LittleEndian.Uint32(data[off+12 : off+16])
		if int(imgOffset)+int(imgSize) > len(data) || imgSize == 0 {
			t.Fatalf("entry %d invalid slice [%d:%d] for len %d", i, imgOffset, imgOffset+imgSize, len(data))
		}
		frame := data[imgOffset : imgOffset+imgSize]
		if sz >= 256 {
			if !bytes.HasPrefix(frame, pngSig) {
				t.Fatalf("entry %d (256px) expected PNG payload", i)
			}
		} else {
			if got := binary.LittleEndian.Uint32(frame[0:4]); got != 40 {
				t.Fatalf("entry %d (%dpx) BITMAPINFOHEADER biSize = %d, want 40", i, sz, got)
			}
			if got := int32(binary.LittleEndian.Uint32(frame[4:8])); got != int32(sz) {
				t.Fatalf("entry %d biWidth = %d, want %d", i, got, sz)
			}
			if got := int32(binary.LittleEndian.Uint32(frame[8:12])); got != int32(sz*2) {
				t.Fatalf("entry %d biHeight = %d, want %d", i, got, sz*2)
			}
		}
	}
}
