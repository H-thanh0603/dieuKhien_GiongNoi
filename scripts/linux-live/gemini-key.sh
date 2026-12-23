# Sourced: GEMINI_API_KEY from the environment, else from the first of these
# files that has a `GEMINI_API_KEY=...` line. The file is read, never run.
if [ -z "${GEMINI_API_KEY:-}" ]; then
  for file in "$HOME/.config/freefall/gemini.env" "$HOME/.config/deskdive/env"; do
    [ -f "$file" ] || continue
    GEMINI_API_KEY="$(sed -n 's/^[[:space:]]*\(export[[:space:]]\+\)\?GEMINI_API_KEY=//p' "$file" | tail -1 | tr -d "\"'[:space:]")"
    [ -n "$GEMINI_API_KEY" ] && break
  done
fi
