package ui

import "math"

// RunOptions configures the LanPulse Windows Client tray application.
type RunOptions struct {
	Minimized         bool
	NoUpdateCheck     bool
	ConfigPath        string
	SecretPath        string
	PipeName          string
	ApplyKeyElevated  func(secret string) error
	RunElevatedUpdate func(stagedPath string) error
}

// RenderTrayIconRGBA renders the LanPulse dark-slate badge with cyan pulse waveform
// and optional amber sleeping_soon dot as an RGBA pixel buffer (width=height=size).
// Visual geometry mirrors Linux lanpulse/ui/tray.py:build_tray_icon().
func RenderTrayIconRGBA(size int, sleepingSoon bool) []byte {
	if size <= 0 {
		size = 64
	}
	buf := make([]byte, size*size*4)
	scale := 64.0 / float64(size)

	// 2x2 supersampling for crisp anti-aliased edges
	const ss = 2
	const invSamples = 1.0 / float64(ss*ss)

	type pt struct{ x, y float64 }
	pulsePts := []pt{
		{12, 34},
		{22, 34},
		{28, 18},
		{36, 46},
		{42, 34},
		{52, 34},
	}

	for py := 0; py < size; py++ {
		for px := 0; px < size; px++ {
			var accR, accG, accB, accA float64
			for sy := 0; sy < ss; sy++ {
				for sx := 0; sx < ss; sx++ {
					cx := (float64(px) + (float64(sx)+0.5)/float64(ss)) * scale
					cy := (float64(py) + (float64(sy)+0.5)/float64(ss)) * scale

					var r, g, b, a float64

					// 1. Rounded slate badge rect: [6..58] x [6..58], radius 14, border width 4 (#38bdf8)
					sdRect := sdRoundedBox(cx-32.0, cy-32.0, 26.0, 26.0, 14.0)
					if sdRect <= 2.0 {
						if sdRect >= -2.0 {
							// Cyan border (#38bdf8)
							r, g, b, a = 56, 189, 248, 255
						} else {
							// Dark slate fill (#0f172a)
							r, g, b, a = 15, 23, 42, 255
						}
					}

					// 2. Cyan pulse waveform polyline (half-width 2.25 -> stroke 4.5)
					minDist := 1e9
					for i := 0; i < len(pulsePts)-1; i++ {
						d := distToSegment(cx, cy, pulsePts[i].x, pulsePts[i].y, pulsePts[i+1].x, pulsePts[i+1].y)
						if d < minDist {
							minDist = d
						}
					}
					if minDist <= 2.25 {
						r, g, b, a = 56, 189, 248, 255
					}

					// 3. Optional amber sleeping_soon dot at (51, 13), radius 9 with #0f172a stroke
					if sleepingSoon {
						dx := cx - 51.0
						dy := cy - 13.0
						dist := math.Hypot(dx, dy)
						if dist <= 10.5 {
							if dist <= 8.0 {
								// Amber #f59e0b
								r, g, b, a = 245, 158, 11, 255
							} else {
								// Dark slate ring #0f172a
								r, g, b, a = 15, 23, 42, 255
							}
						}
					}

					accR += r * (a / 255.0)
					accG += g * (a / 255.0)
					accB += b * (a / 255.0)
					accA += a
				}
			}

			outA := accA * invSamples
			idx := (py*size + px) * 4
			if outA > 0.5 {
				alphaFrac := outA / 255.0
				buf[idx+0] = clampByte((accR * invSamples) / alphaFrac)
				buf[idx+1] = clampByte((accG * invSamples) / alphaFrac)
				buf[idx+2] = clampByte((accB * invSamples) / alphaFrac)
				buf[idx+3] = clampByte(outA)
			}
		}
	}
	return buf
}

func sdRoundedBox(px, py, bx, by, r float64) float64 {
	qx := math.Abs(px) - bx + r
	qy := math.Abs(py) - by + r
	return math.Min(math.Max(qx, qy), 0.0) + math.Hypot(math.Max(qx, 0.0), math.Max(qy, 0.0)) - r
}

func distToSegment(px, py, ax, ay, bx, by float64) float64 {
	vx := bx - ax
	vy := by - ay
	wx := px - ax
	wy := py - ay
	c1 := wx*vx + wy*vy
	if c1 <= 0 {
		return math.Hypot(px-ax, py-ay)
	}
	c2 := vx*vx + vy*vy
	if c2 <= c1 {
		return math.Hypot(px-bx, py-by)
	}
	t := c1 / c2
	projX := ax + t*vx
	projY := ay + t*vy
	return math.Hypot(px-projX, py-projY)
}

func clampByte(v float64) byte {
	if v <= 0 {
		return 0
	}
	if v >= 255 {
		return 255
	}
	return byte(math.Round(v))
}
