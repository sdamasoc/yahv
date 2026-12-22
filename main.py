"""Entry point used both from source and by the packaged executable."""
import sys

from yahv.app import main

if __name__ == "__main__":
    sys.exit(main())
