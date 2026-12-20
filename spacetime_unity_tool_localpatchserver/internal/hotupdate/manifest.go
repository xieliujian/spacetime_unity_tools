package hotupdate

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"
)

const maxInt32 = 1<<31 - 1

var (
	canonicalInteger = regexp.MustCompile(`^(?:0|[1-9][0-9]*)$`)
	manifestMD5      = regexp.MustCompile(`^[0-9a-f]{32}$`)
)

// Entry is the strict VersionEntry returned by the CDN repository.
type Entry struct {
	Encoding        string
	FileListBaseURL string
	FileListNo      int
	SchemaVersion   int
}

// FileRow is one validated six-field manifest record.
type FileRow struct {
	FileName      string
	FileVersion   int
	FileSize      int64
	FileMD5       string
	FileURL       string
	FileSubpackID int
}

// Manifest is the complete resource index for one active version.
type Manifest struct {
	FileListNo int
	Rows       []FileRow
}

// ParseEntry strictly parses an entry and enforces the expected platform contract.
func ParseEntry(data []byte, expectedPlatform string) (Entry, error) {
	if expectedPlatform != "android" && expectedPlatform != "ios" {
		return Entry{}, fmt.Errorf("unsupported platform %q", expectedPlatform)
	}
	raw, err := decodeUniqueJSONObject(data)
	if err != nil {
		return Entry{}, fmt.Errorf("parse entry JSON: %w", err)
	}
	expectedKeys := []string{"encoding", "file_list_base_url", "file_list_no", "schema_version"}
	if !hasExactKeys(raw, expectedKeys) {
		return Entry{}, fmt.Errorf("entry fields do not match current protocol")
	}
	encoding, ok := raw["encoding"].(string)
	if !ok || encoding != "utf-8" {
		return Entry{}, fmt.Errorf("unsupported entry encoding")
	}
	schemaVersion, err := jsonInteger(raw["schema_version"])
	if err != nil || schemaVersion != 1 {
		return Entry{}, fmt.Errorf("unsupported entry schema_version")
	}
	baseURL, ok := raw["file_list_base_url"].(string)
	if !ok || baseURL != "/hotupdate/"+expectedPlatform {
		return Entry{}, fmt.Errorf("entry file_list_base_url does not match platform")
	}
	fileListNo, err := jsonInteger(raw["file_list_no"])
	if err != nil || fileListNo <= 0 || fileListNo > maxInt32 {
		return Entry{}, fmt.Errorf("entry file_list_no must be a positive Int32")
	}
	return Entry{
		Encoding:        encoding,
		FileListBaseURL: baseURL,
		FileListNo:      fileListNo,
		SchemaVersion:   schemaVersion,
	}, nil
}

// ParseManifest strictly parses LF-delimited UTF-8 six-field records.
func ParseManifest(data []byte, expectedFileListNo int) (Manifest, error) {
	if expectedFileListNo <= 0 || expectedFileListNo > maxInt32 {
		return Manifest{}, fmt.Errorf("expected file_list_no must be a positive Int32")
	}
	if len(data) == 0 {
		return Manifest{FileListNo: expectedFileListNo, Rows: []FileRow{}}, nil
	}
	if bytes.HasPrefix(data, []byte{0xef, 0xbb, 0xbf}) {
		return Manifest{}, fmt.Errorf("manifest must not contain a UTF-8 BOM")
	}
	if data[len(data)-1] != '\n' {
		return Manifest{}, fmt.Errorf("non-empty manifest must end with LF")
	}
	if bytes.ContainsRune(data, '\r') || !utf8.Valid(data) {
		return Manifest{}, fmt.Errorf("manifest must be LF-delimited UTF-8")
	}
	lines := strings.Split(string(data[:len(data)-1]), "\n")
	rows := make([]FileRow, 0, len(lines))
	seen := make(map[string]struct{}, len(lines))
	for index, line := range lines {
		lineNumber := index + 1
		fields := strings.Split(line, "\t")
		if len(fields) != 6 {
			return Manifest{}, fmt.Errorf("manifest line %d must contain six fields", lineNumber)
		}
		fileName := fields[0]
		if err := validateLogicalPath(fileName); err != nil {
			return Manifest{}, fmt.Errorf("manifest line %d file_name: %w", lineNumber, err)
		}
		if _, exists := seen[fileName]; exists {
			return Manifest{}, fmt.Errorf("manifest line %d duplicates file_name", lineNumber)
		}
		seen[fileName] = struct{}{}
		fileVersion, err := parseCanonicalInt(fields[1], true)
		if err != nil {
			return Manifest{}, fmt.Errorf("manifest line %d file_version: %w", lineNumber, err)
		}
		if fileVersion > expectedFileListNo {
			return Manifest{}, fmt.Errorf("manifest line %d file_version exceeds FileListNo", lineNumber)
		}
		fileSize, err := parseCanonicalInt(fields[2], false)
		if err != nil {
			return Manifest{}, fmt.Errorf("manifest line %d file_size: %w", lineNumber, err)
		}
		if !manifestMD5.MatchString(fields[3]) {
			return Manifest{}, fmt.Errorf("manifest line %d file_md5 is invalid", lineNumber)
		}
		if fields[4] == "" || containsManifestControl(fields[4]) {
			return Manifest{}, fmt.Errorf("manifest line %d file_url is invalid", lineNumber)
		}
		subpackageID, err := parseCanonicalInt(fields[5], false)
		if err != nil {
			return Manifest{}, fmt.Errorf("manifest line %d file_subpack_id: %w", lineNumber, err)
		}
		if subpackageID != 0 {
			return Manifest{}, fmt.Errorf("manifest line %d uses unsupported subpackage", lineNumber)
		}
		row := FileRow{
			FileName:      fileName,
			FileVersion:   fileVersion,
			FileSize:      int64(fileSize),
			FileMD5:       fields[3],
			FileURL:       fields[4],
			FileSubpackID: subpackageID,
		}
		if _, _, err := ExpectedObjectPath(row); err != nil {
			return Manifest{}, fmt.Errorf("manifest line %d: %w", lineNumber, err)
		}
		rows = append(rows, row)
	}
	return Manifest{FileListNo: expectedFileListNo, Rows: rows}, nil
}

// ExpectedObjectPath maps a row URL to its transfer path and whether it is a compressed resource.
func ExpectedObjectPath(row FileRow) (string, bool, error) {
	directory := "version_" + strconv.Itoa(row.FileVersion)
	rawURL := directory + "/" + escapeManifestPath(row.FileName)
	compressedPath := row.FileName + ".zip"
	compressedURL := directory + "/" + escapeManifestPath(compressedPath)
	switch row.FileURL {
	case rawURL:
		return row.FileName, false, nil
	case compressedURL:
		return compressedPath, true, nil
	default:
		return "", false, fmt.Errorf("file_url does not match FileVersion and FileName")
	}
}

// decodeUniqueJSONObject rejects duplicate keys and trailing JSON values.
func decodeUniqueJSONObject(data []byte) (map[string]any, error) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	first, err := decoder.Token()
	if err != nil {
		return nil, err
	}
	if delimiter, ok := first.(json.Delim); !ok || delimiter != '{' {
		return nil, fmt.Errorf("top-level value must be an object")
	}
	result := map[string]any{}
	for decoder.More() {
		keyToken, err := decoder.Token()
		if err != nil {
			return nil, err
		}
		key, ok := keyToken.(string)
		if !ok {
			return nil, fmt.Errorf("object key must be a string")
		}
		if _, exists := result[key]; exists {
			return nil, fmt.Errorf("duplicate object key %q", key)
		}
		var value any
		if err := decoder.Decode(&value); err != nil {
			return nil, err
		}
		result[key] = value
	}
	closing, err := decoder.Token()
	if err != nil || closing != json.Delim('}') {
		return nil, fmt.Errorf("unterminated JSON object")
	}
	if _, err := decoder.Token(); err != io.EOF {
		return nil, fmt.Errorf("trailing JSON value")
	}
	return result, nil
}

// jsonInteger requires an exact JSON integer rather than a string, bool, float, or exponent.
func jsonInteger(value any) (int, error) {
	number, ok := value.(json.Number)
	if !ok {
		return 0, fmt.Errorf("value is not a JSON integer")
	}
	return parseCanonicalInt(string(number), false)
}

// parseCanonicalInt rejects leading zeros, signs, whitespace, overflow, and non-decimal text.
func parseCanonicalInt(value string, positive bool) (int, error) {
	if !canonicalInteger.MatchString(value) {
		return 0, fmt.Errorf("not canonical decimal integer")
	}
	parsed, err := strconv.ParseInt(value, 10, 64)
	if err != nil || parsed > maxInt32 || (positive && parsed == 0) {
		return 0, fmt.Errorf("outside allowed Int32 range")
	}
	return int(parsed), nil
}

// validateLogicalPath enforces portable relative resource paths from the client protocol.
func validateLogicalPath(value string) error {
	if value == "" || strings.HasPrefix(value, "/") || strings.Contains(value, "\\") {
		return fmt.Errorf("must be a relative POSIX path")
	}
	if len(value) >= 2 && value[1] == ':' {
		return fmt.Errorf("must not contain a drive prefix")
	}
	if containsManifestControl(value) {
		return fmt.Errorf("contains control characters")
	}
	for _, segment := range strings.Split(value, "/") {
		if segment == "" || segment == "." || segment == ".." {
			return fmt.Errorf("contains an unsafe path segment")
		}
	}
	return nil
}

// containsManifestControl checks bytes that cannot appear in protocol text fields.
func containsManifestControl(value string) bool {
	for _, char := range value {
		if char < 0x20 || char == 0x7f {
			return true
		}
	}
	return false
}

// escapeManifestPath mirrors Python urllib.parse.quote(..., safe="/") for protocol URLs.
func escapeManifestPath(value string) string {
	const hexDigits = "0123456789ABCDEF"
	var builder strings.Builder
	for _, current := range []byte(value) {
		isUnreserved := (current >= 'a' && current <= 'z') || (current >= 'A' && current <= 'Z') ||
			(current >= '0' && current <= '9') || current == '-' || current == '_' || current == '.' ||
			current == '~' || current == '/'
		if isUnreserved {
			builder.WriteByte(current)
			continue
		}
		builder.WriteByte('%')
		builder.WriteByte(hexDigits[current>>4])
		builder.WriteByte(hexDigits[current&0x0f])
	}
	return builder.String()
}

// hasExactKeys verifies that an object contains every expected field and no extras.
func hasExactKeys(values map[string]any, expected []string) bool {
	if len(values) != len(expected) {
		return false
	}
	for _, key := range expected {
		if _, exists := values[key]; !exists {
			return false
		}
	}
	return true
}
