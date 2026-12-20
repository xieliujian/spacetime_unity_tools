//go:build !windows

package hotupdate

import "os"

// atomicReplaceFile uses the same-directory rename guarantee provided by Unix filesystems.
func atomicReplaceFile(source, target string) error {
	return os.Rename(source, target)
}
