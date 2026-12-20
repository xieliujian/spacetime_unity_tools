//go:build windows

package hotupdate

import "golang.org/x/sys/windows"

// atomicReplaceFile replaces state.json with write-through semantics on Windows.
func atomicReplaceFile(source, target string) error {
	sourcePointer, err := windows.UTF16PtrFromString(source)
	if err != nil {
		return err
	}
	targetPointer, err := windows.UTF16PtrFromString(target)
	if err != nil {
		return err
	}
	flags := uint32(windows.MOVEFILE_REPLACE_EXISTING | windows.MOVEFILE_WRITE_THROUGH)
	return windows.MoveFileEx(sourcePointer, targetPointer, flags)
}
