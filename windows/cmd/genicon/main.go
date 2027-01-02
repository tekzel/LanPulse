package main

import (
	"bytes"
	"encoding/binary"
	"flag"
	"fmt"
	"image"
	"image/png"
	"os"
	"path/filepath"

	"github.com/tekzel/LanPulse/windows/internal/ui"
)

func main() {
	outPath := flag.String("out", "lanpulse.ico", "Output .ico file path")
	flag.Parse()

	data, err := EncodeICO([]int{16, 32, 48, 256})
	if err != nil {
		fmt.Fprintf(os.Stderr, "failed to generate icon: %v\n", err)
		os.Exit(1)
	}
	if err := os.MkdirAll(filepath.Dir(*outPath), 0o755); err != nil {
		fmt.Fprintf(os.Stderr, "failed to create output dir: %v\n", err)
		os.Exit(1)
	}
	if err := os.WriteFile(*outPath, data, 0o644); err != nil {
		fmt.Fprintf(os.Stderr, "failed to write %s: %v\n", *outPath, err)
		os.Exit(1)
	}
}

// EncodeICO builds a multi-resolution Windows ICO container from LanPulse's programmatic tray icon.
// Sizes < 256 are encoded as 32-bit BGRA DIB frames (+ 1-bpp AND mask) for universal Win32/Inno Setup
// compatibility, and size 256 is encoded as a PNG frame per Microsoft Vista+ ICO guidelines.
func EncodeICO(sizes []int) ([]byte, error) {
	if len(sizes) == 0 {
		return nil, fmt.Errorf("at least one icon size is required")
	}

	frames := make([][]byte, len(sizes))
	for i, sz := range sizes {
		if sz <= 0 || sz > 256 {
			return nil, fmt.Errorf("unsupported icon size %d (must be 1..256)", sz)
		}
		rgba := ui.RenderTrayIconRGBA(sz, false)
		if sz >= 256 {
			frame, err := encodePNGFrame(sz, rgba)
			if err != nil {
				return nil, err
			}
			frames[i] = frame
		} else {
			frames[i] = encodeDIBFrame(sz, rgba)
		}
	}

	var out bytes.Buffer
	// ICONDIR header (6 bytes)
	_ = binary.Write(&out, binary.LittleEndian, uint16(0)) // reserved
	_ = binary.Write(&out, binary.LittleEndian, uint16(1)) // type = ICO
	_ = binary.Write(&out, binary.LittleEndian, uint16(len(sizes)))

	offset := uint32(6 + 16*len(sizes))
	for i, sz := range sizes {
		dim := byte(sz)
		if sz == 256 {
			dim = 0
		}
		// ICONDIRENTRY (16 bytes)
		out.WriteByte(dim)
		out.WriteByte(dim)
		out.WriteByte(0) // color count
		out.WriteByte(0) // reserved
		_ = binary.Write(&out, binary.LittleEndian, uint16(1))  // planes
		_ = binary.Write(&out, binary.LittleEndian, uint16(32)) // bpp
		_ = binary.Write(&out, binary.LittleEndian, uint32(len(frames[i])))
		_ = binary.Write(&out, binary.LittleEndian, offset)
		offset += uint32(len(frames[i]))
	}

	for _, f := range frames {
		out.Write(f)
	}
	return out.Bytes(), nil
}

func encodePNGFrame(size int, rgba []byte) ([]byte, error) {
	img := &image.NRGBA{
		Pix:    rgba,
		Stride: size * 4,
		Rect:   image.Rect(0, 0, size, size),
	}
	var buf bytes.Buffer
	if err := png.Encode(&buf, img); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func encodeDIBFrame(size int, rgba []byte) []byte {
	andStride := ((size + 31) / 32) * 4
	xorSize := size * size * 4
	andSize := andStride * size

	var buf bytes.Buffer
	buf.Grow(40 + xorSize + andSize)

	// BITMAPINFOHEADER (40 bytes)
	_ = binary.Write(&buf, binary.LittleEndian, uint32(40))                // biSize
	_ = binary.Write(&buf, binary.LittleEndian, int32(size))               // biWidth
	_ = binary.Write(&buf, binary.LittleEndian, int32(size*2))             // biHeight (XOR + AND)
	_ = binary.Write(&buf, binary.LittleEndian, uint16(1))                 // biPlanes
	_ = binary.Write(&buf, binary.LittleEndian, uint16(32))                // biBitCount
	_ = binary.Write(&buf, binary.LittleEndian, uint32(0))                 // biCompression = BI_RGB
	_ = binary.Write(&buf, binary.LittleEndian, uint32(xorSize+andSize))   // biSizeImage
	_ = binary.Write(&buf, binary.LittleEndian, int32(0))                  // biXPelsPerMeter
	_ = binary.Write(&buf, binary.LittleEndian, int32(0))                  // biYPelsPerMeter
	_ = binary.Write(&buf, binary.LittleEndian, uint32(0))                 // biClrUsed
	_ = binary.Write(&buf, binary.LittleEndian, uint32(0))                 // biClrImportant

	// XOR mask: bottom-up BGRA rows
	for y := size - 1; y >= 0; y-- {
		for x := 0; x < size; x++ {
			idx := (y*size + x) * 4
			r, g, b, a := rgba[idx], rgba[idx+1], rgba[idx+2], rgba[idx+3]
			buf.WriteByte(b)
			buf.WriteByte(g)
			buf.WriteByte(r)
			buf.WriteByte(a)
		}
	}

	// AND mask: bottom-up 1-bpp (1 = transparent where alpha == 0)
	row := make([]byte, andStride)
	for y := size - 1; y >= 0; y-- {
		clear(row)
		for x := 0; x < size; x++ {
			a := rgba[(y*size+x)*4+3]
			if a == 0 {
				row[x/8] |= 1 << (7 - uint(x%8))
			}
		}
		buf.Write(row)
	}

	return buf.Bytes()
}
