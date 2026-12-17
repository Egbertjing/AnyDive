import os
import resource


class FDTable:
    FD_TABLE_SIZE = 16384

    @staticmethod
    def presize() -> None:
        last_fd = min(FDTable.FD_TABLE_SIZE, resource.getrlimit(resource.RLIMIT_NOFILE)[0]) - 1
        fd = os.open(os.devnull, os.O_RDONLY)
        try:
            if fd < last_fd:
                os.dup2(fd, last_fd, inheritable=False)
        finally:
            os.close(fd)


FDTable.presize()
