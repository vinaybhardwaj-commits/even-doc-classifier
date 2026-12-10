# Drive sweep runbook (hospital Mac)

`mrd/drive_sweep.py` runs hourly, copies new Drive files into `gs://clinical-infra-mrd-drive-mirror/objects/<sha256><ext>`,
and appends receipts to `_RECEIPTS.csv` in the inbox folder. It replaces Drive for desktop.

## Install
```
mkdir -p ~/.mrd-sweep && chmod 700 ~/.mrd-sweep
python3 -m venv ~/.mrd-sweep/venv
~/.mrd-sweep/venv/bin/pip install -r requirements-sweep.txt
```
Place `~/.mrd-sweep/config.json` (roots inbox/rcr/shwetha folder ids, `receipts_root`, `bucket`, `project`) and
`~/.mrd-sweep/token.json` (authorized-user JSON: client_id, client_secret, refresh_token, type). Then:
```
chmod 600 ~/.mrd-sweep/token.json ~/.mrd-sweep/config.json
```
The sweeper refuses to run if token.json is group/world readable.

`config.json` may also set `"workers": 8` (copy threads; default 8). Folders are listed by 16 threads and copying starts as files are found.
The log shows progress every 100 files with counts and MB/s.
Pending receipt rows are kept in `~/.mrd-sweep/inbox.receipts.jsonl` and retried each run if `_RECEIPTS.csv` cannot be updated.

## Test
```
~/.mrd-sweep/venv/bin/python mrd/drive_sweep.py --dry-run --once-root inbox
```

## Load the job
```
sed -e "s#__HOME__#$HOME#g" -e "s#__REPO__#/path/to/repo#g" deploy/sweep_launchd.plist.tmpl > ~/Library/LaunchAgents/in.even.mrd-drive-sweep.plist
launchctl load ~/Library/LaunchAgents/in.even.mrd-drive-sweep.plist
```
Unload with `launchctl unload` on the same path.

## Check
`tail -f ~/.mrd-sweep/sweep.log`. Each run prints per-root counts. Overlapping runs exit 0 ("another sweep is running").
Per-root state: `~/.mrd-sweep/<root>.jsonl` (also uploaded to `manifest/sweep_<root>.jsonl`). Rows with status `error` retry next run.

## Rotate the token
1. Generate a new authorized-user JSON with the three scopes (drive.readonly, drive.file, devstorage.read_write).
2. Write it to `~/.mrd-sweep/token.json.new`, `chmod 600`, then `mv` over `token.json`. The next run picks it up.
3. Revoke the old refresh token in the Google account's security page.
Never commit or message the token.

## Notes
`drive.file` only lets the app update files it created. If `_RECEIPTS.csv` was made by someone else, delete it so the sweeper recreates it.
