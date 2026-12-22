#!/bin/zsh
# One visible entry in Finder. Resolve aliases and paths containing spaces.
exec /bin/zsh "${0:A:h}/scripts/start.command" "$@"
