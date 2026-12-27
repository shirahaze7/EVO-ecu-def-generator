"""参照データ（ROM＋定義XMLペア）を自動ダウンロードする。

定義XML: ripnet/evo リポジトリ（GoldenEvo系定義）
ROM:     TunedBySaeedAli78 ライブラリ
どちらも再配布せず、利用者の環境で取得する。
"""
import os
import re
import time
import urllib.parse
import urllib.error
import urllib.request

import sys
APP_DIR = (os.path.dirname(os.path.abspath(sys.executable))
           if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
REF_DIR = os.path.join(APP_DIR, "reference")
XML_REPO = "https://raw.githubusercontent.com/ripnet/evo/master/ROM-XMLs/"
LIBRARY = "https://www.tunedbysaeedali78.com"


LOG = print


def _reason(e):
    if isinstance(e, urllib.error.HTTPError) and e.code == 429:
        return "ダウンロード先のレート制限（HTTP 429）"
    return str(e)


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ecu-def-generator"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def fetch_xmls(log=print):
    """Evolution X の定義XML一覧を GitHub API で取得して保存する。"""
    import json
    api = "https://api.github.com/repos/ripnet/evo/contents/ROM-XMLs"
    items = json.loads(_get(api))
    xml_dir = os.path.join(REF_DIR, "xml")
    os.makedirs(xml_dir, exist_ok=True)
    names = []
    for it in items:
        name = it["name"]
        if "Evolution X" in name and name.lower().endswith(".xml"):
            dest = os.path.join(xml_dir, name)
            if not os.path.exists(dest):
                data = _get(XML_REPO + urllib.parse.quote(name))
                with open(dest, "wb") as fh:
                    fh.write(data)
                time.sleep(0.2)
            names.append(name)
    base = os.path.join(REF_DIR, "evo10base.xml")
    if not os.path.exists(base):
        with open(base, "wb") as fh:
            fh.write(_get(XML_REPO + "evo10base.xml"))
    log(f"定義XML: {len(names)}件")
    return names


def fetch_roms(xml_names, log=print, progress=None):
    rom_dir = os.path.join(REF_DIR, "rom")
    os.makedirs(rom_dir, exist_ok=True)
    ids = sorted({n[:8] for n in xml_names if n[:8].isdigit()})
    got = 0
    failed = []
    # ROMが存在しないIDは記録して再検索しない（reference/.notfound.json を消すと再確認）
    import json
    nf_path = os.path.join(REF_DIR, ".notfound.json")
    notfound = set()
    if os.path.exists(nf_path):
        try:
            notfound = set(json.load(open(nf_path)))
        except Exception:
            notfound = set()
    for idx, ecu in enumerate(ids):
        if progress:
            progress(idx / max(len(ids), 1))
        if any(f.startswith(ecu) for f in os.listdir(rom_dir)):
            got += 1
            continue
        if ecu in notfound:
            continue
        try:
            html = _get(f"{LIBRARY}/downloads/bins?q={ecu}").decode("utf-8", "replace")
        except Exception as e:
            log(f"{ecu}: 検索失敗 {e}")
            failed.append((ecu, _reason(e)))
            continue
        hits = re.findall(
            r'href="(/api/library/source-files/[a-f0-9]+)"[^>]*aria-label="Download ([^"]+)"',
            html)
        hits = [(u, n) for u, n in hits if ecu in n]
        # 純正らしいファイル名を優先（etune/Mode23等を避ける）
        hits.sort(key=lambda x: (any(k in x[1].lower() for k in
                                     ("etune", "mode23", "tuned", "stage")), len(x[1])))
        if not hits:
            log(f"{ecu}: ROM見つからず")
            notfound.add(ecu)
            continue
        url, name = hits[0]
        try:
            data = _get(LIBRARY + url)
        except Exception as e:
            log(f"{ecu}: ダウンロード失敗 {e}")
            failed.append((ecu, _reason(e)))
            continue
        if len(data) != 1048576:
            log(f"{ecu}: サイズ不正 ({len(data)}) スキップ")
            failed.append((ecu, f"サイズ不正 ({len(data)}バイト)"))
            continue
        with open(os.path.join(rom_dir, name), "wb") as fh:
            fh.write(data)
        got += 1
        log(f"{ecu}: {name}")
        time.sleep(1.0)
    try:
        with open(nf_path, "w") as fh:
            json.dump(sorted(notfound), fh)
    except Exception:
        pass
    log(f"ROM: {got}件（ペアとして使えるもの）")
    return got, failed


def fetch_all(log=print, progress=None, confirm_retry=None):
    """参照データを取得する。失敗分があれば confirm_retry(got, failed) に
    再取得するかどうかを聞き、True の間だけ取り直す。"""
    global LOG
    LOG = log
    names = fetch_xmls(log)
    got, failed = fetch_roms(names, log, progress=progress)
    while failed and confirm_retry is not None and confirm_retry(got, failed):
        log(f"未取得{len(failed)}件を再取得します…")
        got, failed = fetch_roms(names, log, progress=progress)
    if failed:
        log(f"注意: {len(failed)}件が取得できませんでした: "
            f"{', '.join(ecu for ecu, _ in failed)}")
    return got


if __name__ == "__main__":
    fetch_all()
