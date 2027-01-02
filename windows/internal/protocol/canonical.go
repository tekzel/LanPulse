package protocol

import (
	"bytes"
	"encoding/json"
	"fmt"
	"math"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"unicode/utf16"
)

// PythonFloat represents a float64 value serialized with Python json.dumps float semantics
// (always emitting ".0" for whole numbers so HMAC-SHA256 signatures match Python byte-for-byte).
type PythonFloat float64

// Float wraps a float64 as a PythonFloat.
func Float(v float64) PythonFloat {
	return PythonFloat(v)
}

// MarshalJSON implements json.Marshaler so wire JSON matches CanonicalJSON.
func (f PythonFloat) MarshalJSON() ([]byte, error) {
	s, err := formatPythonFloat(float64(f))
	if err != nil {
		return nil, err
	}
	return []byte(s), nil
}

func formatPythonFloat(v float64) (string, error) {
	if math.IsNaN(v) || math.IsInf(v, 0) {
		return "", fmt.Errorf("non-finite float not supported in canonical JSON: %v", v)
	}
	s := strconv.FormatFloat(v, 'f', -1, 64)
	if math.Abs(v) >= 1e16 || (v != 0 && math.Abs(v) < 1e-4) {
		s = strconv.FormatFloat(v, 'g', -1, 64)
	}
	if !strings.ContainsAny(s, ".eE") {
		s += ".0"
	}
	return s, nil
}

// CanonicalJSON serializes payload deterministically matching Python's
// json.dumps({k: v for k, v in payload.items() if k != "sig"}, sort_keys=True, separators=(",", ":")).
func CanonicalJSON(payload map[string]any) ([]byte, error) {
	return marshalCanonicalMap(payload, true)
}

// MarshalWireJSON serializes a payload including "sig" with the exact same canonical format.
func MarshalWireJSON(payload map[string]any) ([]byte, error) {
	return marshalCanonicalMap(payload, false)
}

func marshalCanonicalMap(payload map[string]any, excludeSig bool) ([]byte, error) {
	var buf bytes.Buffer
	if err := writeMap(&buf, payload, excludeSig); err != nil {
		return nil, err
	}
	return buf.Bytes(), nil
}

func writeMap(buf *bytes.Buffer, m map[string]any, excludeSig bool) error {
	keys := make([]string, 0, len(m))
	for k := range m {
		if excludeSig && k == "sig" {
			continue
		}
		keys = append(keys, k)
	}
	sort.Strings(keys)

	buf.WriteByte('{')
	for i, k := range keys {
		if i > 0 {
			buf.WriteByte(',')
		}
		writePythonString(buf, k)
		buf.WriteByte(':')
		if err := writeValue(buf, m[k]); err != nil {
			return err
		}
	}
	buf.WriteByte('}')
	return nil
}

func writePythonString(buf *bytes.Buffer, s string) {
	buf.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			buf.WriteString(`\"`)
		case '\\':
			buf.WriteString(`\\`)
		case '\b':
			buf.WriteString(`\b`)
		case '\f':
			buf.WriteString(`\f`)
		case '\n':
			buf.WriteString(`\n`)
		case '\r':
			buf.WriteString(`\r`)
		case '\t':
			buf.WriteString(`\t`)
		default:
			if r < 0x20 {
				fmt.Fprintf(buf, `\u%04x`, r)
			} else if r < 0x80 {
				buf.WriteRune(r)
			} else if r <= 0xFFFF {
				fmt.Fprintf(buf, `\u%04x`, r)
			} else {
				r1, r2 := utf16.EncodeRune(r)
				fmt.Fprintf(buf, `\u%04x\u%04x`, r1, r2)
			}
		}
	}
	buf.WriteByte('"')
}

func writeValue(buf *bytes.Buffer, val any) error {
	if val == nil {
		buf.WriteString("null")
		return nil
	}
	switch v := val.(type) {
	case bool:
		if v {
			buf.WriteString("true")
		} else {
			buf.WriteString("false")
		}
		return nil
	case string:
		writePythonString(buf, v)
		return nil
	case json.Number:
		s := v.String()
		if s == "" {
			buf.WriteString("0")
			return nil
		}
		buf.WriteString(s)
		return nil
	case PythonFloat:
		s, err := formatPythonFloat(float64(v))
		if err != nil {
			return err
		}
		buf.WriteString(s)
		return nil
	case int:
		buf.WriteString(strconv.Itoa(v))
		return nil
	case int8:
		buf.WriteString(strconv.FormatInt(int64(v), 10))
		return nil
	case int16:
		buf.WriteString(strconv.FormatInt(int64(v), 10))
		return nil
	case int32:
		buf.WriteString(strconv.FormatInt(int64(v), 10))
		return nil
	case int64:
		buf.WriteString(strconv.FormatInt(v, 10))
		return nil
	case uint:
		buf.WriteString(strconv.FormatUint(uint64(v), 10))
		return nil
	case uint8:
		buf.WriteString(strconv.FormatUint(uint64(v), 10))
		return nil
	case uint16:
		buf.WriteString(strconv.FormatUint(uint64(v), 10))
		return nil
	case uint32:
		buf.WriteString(strconv.FormatUint(uint64(v), 10))
		return nil
	case uint64:
		buf.WriteString(strconv.FormatUint(v, 10))
		return nil
	case float32:
		s, err := formatPythonFloat(float64(v))
		if err != nil {
			return err
		}
		buf.WriteString(s)
		return nil
	case float64:
		s, err := formatPythonFloat(v)
		if err != nil {
			return err
		}
		buf.WriteString(s)
		return nil
	case map[string]any:
		return writeMap(buf, v, false)
	case []string:
		buf.WriteByte('[')
		for i, item := range v {
			if i > 0 {
				buf.WriteByte(',')
			}
			writePythonString(buf, item)
		}
		buf.WriteByte(']')
		return nil
	case []any:
		buf.WriteByte('[')
		for i, item := range v {
			if i > 0 {
				buf.WriteByte(',')
			}
			if err := writeValue(buf, item); err != nil {
				return err
			}
		}
		buf.WriteByte(']')
		return nil
	default:
		rv := reflect.ValueOf(val)
		if rv.Kind() == reflect.Slice {
			if rv.IsNil() {
				buf.WriteString("[]")
				return nil
			}
			buf.WriteByte('[')
			for i := 0; i < rv.Len(); i++ {
				if i > 0 {
					buf.WriteByte(',')
				}
				if err := writeValue(buf, rv.Index(i).Interface()); err != nil {
					return err
				}
			}
			buf.WriteByte(']')
			return nil
		}
		return fmt.Errorf("unsupported type in canonical JSON: %T", val)
	}
}
