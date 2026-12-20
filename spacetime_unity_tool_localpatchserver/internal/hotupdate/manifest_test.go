package hotupdate

import (
	"strings"
	"testing"
)

func TestParseEntryAcceptsCurrentProtocol(t *testing.T) {
	data := []byte(`{"encoding":"utf-8","file_list_base_url":"/hotupdate/android","file_list_no":2,"schema_version":1}`)
	entry, err := ParseEntry(data, "android")
	if err != nil {
		t.Fatalf("ParseEntry() error = %v", err)
	}
	if entry.FileListNo != 2 || entry.FileListBaseURL != "/hotupdate/android" {
		t.Fatalf("ParseEntry() = %+v", entry)
	}
}

func TestParseEntryRejectsProtocolViolations(t *testing.T) {
	valid := `{"encoding":"utf-8","file_list_base_url":"/hotupdate/android","file_list_no":2,"schema_version":1}`
	cases := map[string]string{
		"duplicate key":   `{"encoding":"utf-8","encoding":"utf-8","file_list_base_url":"/hotupdate/android","file_list_no":2,"schema_version":1}`,
		"wrong platform":  strings.Replace(valid, "/hotupdate/android", "/hotupdate/ios", 1),
		"wrong schema":    strings.Replace(valid, `"schema_version":1`, `"schema_version":2`, 1),
		"wrong encoding":  strings.Replace(valid, `"utf-8"`, `"gbk"`, 1),
		"extra field":     strings.Replace(valid, `}`, `,"extra":true}`, 1),
		"zero version":    strings.Replace(valid, `"file_list_no":2`, `"file_list_no":0`, 1),
		"trailing object": valid + `{}`,
	}
	for name, data := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := ParseEntry([]byte(data), "android"); err == nil {
				t.Fatal("ParseEntry() error = nil, want error")
			}
		})
	}
}

func TestParseManifestAcceptsIncrementalHistoricalRows(t *testing.T) {
	data := []byte(
		"config/item\t2\t123\t0123456789abcdef0123456789abcdef\tversion_2/config/item.zip\t0\n" +
			"ui/login.assetbundle\t1\t456\tfedcba9876543210fedcba9876543210\tversion_1/ui/login.assetbundle\t0\n",
	)
	manifest, err := ParseManifest(data, 2)
	if err != nil {
		t.Fatalf("ParseManifest() error = %v", err)
	}
	if len(manifest.Rows) != 2 || manifest.Rows[1].FileVersion != 1 {
		t.Fatalf("ParseManifest() = %+v", manifest)
	}
	path, compressed, err := ExpectedObjectPath(manifest.Rows[0])
	if err != nil || path != "config/item.zip" || !compressed {
		t.Fatalf("ExpectedObjectPath() = %q, %v, %v", path, compressed, err)
	}
}

func TestParseManifestRejectsProtocolViolations(t *testing.T) {
	row := "config/item\t2\t123\t0123456789abcdef0123456789abcdef\tversion_2/config/item.zip\t0\n"
	cases := map[string][]byte{
		"bom":                   append([]byte{0xef, 0xbb, 0xbf}, []byte(row)...),
		"crlf":                  []byte(strings.ReplaceAll(row, "\n", "\r\n")),
		"missing final lf":      []byte(strings.TrimSuffix(row, "\n")),
		"wrong column count":    []byte(strings.Replace(row, "\t0\n", "\n", 1)),
		"duplicate file":        []byte(row + row),
		"future file version":   []byte(strings.Replace(row, "\t2\t", "\t3\t", 1)),
		"non-zero subpackage":   []byte(strings.Replace(row, "\t0\n", "\t1\n", 1)),
		"bad md5":               []byte(strings.Replace(row, "0123456789abcdef0123456789abcdef", "0123", 1)),
		"wrong version url":     []byte(strings.Replace(row, "version_2/config/item.zip", "version_1/config/item.zip", 1)),
		"wrong logical url":     []byte(strings.Replace(row, "config/item.zip", "config/other.zip", 1)),
		"absolute file name":    []byte(strings.Replace(row, "config/item", "/config/item", 1)),
		"parent traversal name": []byte(strings.Replace(row, "config/item", "config/../item", 1)),
		"leading zero size":     []byte(strings.Replace(row, "\t123\t", "\t0123\t", 1)),
	}
	for name, data := range cases {
		t.Run(name, func(t *testing.T) {
			if _, err := ParseManifest(data, 2); err == nil {
				t.Fatal("ParseManifest() error = nil, want error")
			}
		})
	}
}

func TestParseManifestAllowsEmptyCompleteSnapshot(t *testing.T) {
	manifest, err := ParseManifest(nil, 3)
	if err != nil {
		t.Fatalf("ParseManifest(empty) error = %v", err)
	}
	if len(manifest.Rows) != 0 {
		t.Fatalf("Rows = %d, want 0", len(manifest.Rows))
	}
}
