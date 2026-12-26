"""Cleanup for the private folders opened in Finder by the Mac tests."""
import errno, os, shutil

def remove_test_folder(folder):
    def finish(op, path, error):
        # Finder can save the view after rmtree has already visited this folder.
        if op is not os.rmdir or error[1].errno != errno.ENOTEMPTY or os.listdir(path) != [".DS_Store"]:
            raise error[1]
        os.unlink(os.path.join(path, ".DS_Store"))
        os.rmdir(path)
    shutil.rmtree(folder, onerror=finish)
