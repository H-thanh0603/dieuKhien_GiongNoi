# Click by name (Chrome)

Lets `freefall-live --ptt` click a link or button of the page in front by the
name you say ("bấm vào Đăng ký", "mở video của Trúc Nhân").

1. `python -I src/freefall/live/page.py install` registers the local helper with Chrome.
2. In `chrome://extensions`, turn on Developer mode, choose "Load unpacked" and
   pick this folder.

Remove it from `chrome://extensions`, then `python -I src/freefall/live/page.py uninstall`.

## What it sends where

Nothing leaves the browser until you ask to click something. Then the names of
up to 150 visible links, buttons and fields go to the freefall process on this
computer, which sends them with your request to Google's decision model. A name
can be a video title, a person in a chat list or a mail subject. What is typed
in fields is never read, and password fields are skipped.

The extension opens no network port: Chrome starts the helper, and the helper
listens on a socket in `$XDG_RUNTIME_DIR` that only your user can open.

## Limits

Only what is visible in the tab in front, not inside frames. Some sites ignore
clicks made by a script. Buttons that send, delete, pay or sign in are not
clicked for you. Chrome's own pages and the Web Store cannot be read.
