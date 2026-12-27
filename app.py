"""EcuFlash定義ファイル生成ツール (Windows GUI / CLI)

使い方:
  GUI:  python app.py
  CLI:  python app.py <ROMファイル> [--reference reference] [--out 出力フォルダ] [--top 5]
"""
import argparse
import os
import sys
import threading

import core

APP_DIR = (os.path.dirname(os.path.abspath(sys.executable))
           if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
DEFAULT_REF = os.path.join(APP_DIR, "reference")


def run_generate(rom_path, ref_dir, out_dir, top_n=5, log=print, download_reference=True, progress=None, confirm_retry=None):
    with open(rom_path, "rb") as fh:
        rom = fh.read()
    ecu_id = core.read_ecu_id(rom)
    log(f"ROM: {os.path.basename(rom_path)} ({len(rom)} bytes)")
    log(f"ECU ID: {ecu_id or '不明'}")
    if download_reference:
        log("参照データをダウンロードします（取得済みのものはスキップ）…")
        import fetch_reference
        fetch_reference.REF_DIR = ref_dir
        fetch_reference.fetch_all(
            log=log, confirm_retry=confirm_retry,
            progress=(lambda f: progress(f * 0.4, "参照データをダウンロード中"))
            if progress else None)
    pairs = core.scan_reference_dir(ref_dir) if os.path.isdir(ref_dir) else []
    if not pairs:
        raise SystemExit("参照データがありません。「参照データをダウンロードする」に"
                         "チェックを入れて実行してください。")
    # exclude the target itself if it is in the reference set
    pairs = [p for p in pairs if p.ecu_id != ecu_id] or pairs
    gen_start = 0.4 if download_reference else 0.0
    xml_text, results, omap, ranked = core.generate_multi(
        rom, pairs, top_n=top_n,
        progress=(lambda f: progress(gen_start + f * (1 - gen_start), "定義を生成中"))
        if progress else None)
    log("参照ROM (類似度順): " + ", ".join(f"{p.ecu_id}({s:.2f})" for p, s in ranked[:top_n]))
    counts = core.summary(results)
    log(f"テーブル {len(results)}件: high={counts.get('high',0)} "
        f"medium={counts.get('medium',0)} low={counts.get('low',0)}")
    os.makedirs(out_dir, exist_ok=True)
    name = ecu_id or os.path.splitext(os.path.basename(rom_path))[0]
    xml_path = os.path.join(out_dir, f"{name}.xml")
    csv_path = os.path.join(out_dir, f"{name}_report.csv")
    with open(xml_path, "w", encoding="utf-8") as fh:
        fh.write(xml_text)
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(core.report_csv(results))
    # evo10base is required by the generated definition
    base_src = os.path.join(ref_dir, "evo10base.xml")
    if os.path.exists(base_src):
        import shutil
        shutil.copy(base_src, os.path.join(out_dir, "evo10base.xml"))
    log(f"出力: {xml_path}")
    log(f"レポート: {csv_path}")
    low = [r for r in results if r.confidence == "low"]
    if low:
        log(f"注意: 信頼度lowが{len(low)}件あります。レポートで確認してください。")
    return xml_path, csv_path


def gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext

    root = tk.Tk()
    root.title("EcuFlash定義ファイル生成ツール")
    root.geometry("720x680")

    rom_var = tk.StringVar()
    ref_var = tk.StringVar(value=DEFAULT_REF)
    out_var = tk.StringVar(value=os.path.join(APP_DIR, "output"))
    top_var = tk.IntVar(value=5)
    dl_var = tk.BooleanVar(value=True)

    def row(label, var, cmd, help_text=""):
        f = tk.Frame(root); f.pack(fill="x", padx=8, pady=(4, 0))
        tk.Label(f, text=label, width=16, anchor="w").pack(side="left")
        tk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True)
        tk.Button(f, text="参照", command=cmd).pack(side="left", padx=4)
        if help_text:
            tk.Label(root, text=help_text, justify="left", anchor="w",
                     wraplength=680, fg="gray").pack(fill="x", padx=(124, 8))

    row("対象ROM", rom_var,
        lambda: rom_var.set(filedialog.askopenfilename(
            filetypes=[("ROM", "*.hex *.bin"), ("すべて", "*.*")]) or rom_var.get()),
        "定義ファイルを作りたいROMです。EcuFlashで吸い出した .hex / .bin を選んでください。"
        "ECU IDは自動で読み取ります。")
    row("参照データ", ref_var,
        lambda: ref_var.set(filedialog.askdirectory() or ref_var.get()),
        "参照データ（既知のROM＋定義XMLのペア集）の保存先です。")
    row("出力フォルダ", out_var,
        lambda: out_var.set(filedialog.askdirectory() or out_var.get()),
        "生成した定義XMLとレポートCSVの保存先です。XMLはEcuFlashの"
        " rommetadata\\mitsubishi\\evo にコピーして使います。")

    f = tk.Frame(root); f.pack(fill="x", padx=8, pady=4)
    tk.Label(f, text="参照ROM数(投票)", width=16, anchor="w").pack(side="left")
    tk.Spinbox(f, from_=1, to=10, textvariable=top_var, width=5).pack(side="left")
    tk.Label(root, justify="left", anchor="w", wraplength=680, fg="gray", text=(
        "アドレス決定の投票に使う参照ROMの数です。対象ROMに近い順に使います。"
        "多いほど安定しますが、生成に時間がかかります（通常は5で十分です）。")
        ).pack(fill="x", padx=(124, 8))

    tk.Label(root, justify="left", anchor="w", wraplength=680, text=(
        "参照データとは、既知のROMと定義XMLのペア集です。対象ROMに近い参照ROMを"
        "選び、その定義のテーブルアドレスを移植して新しい定義を生成します。"
        "参照データはソフトに同梱されていないため、初回はダウンロードが必要です。"
        "チェックを入れると、未取得分をすべてダウンロードしてから生成します"
        "（取得済みのものはスキップします）。")).pack(fill="x", padx=8, pady=4)
    tk.Checkbutton(root, text="参照データをダウンロードする",
                   variable=dl_var).pack(anchor="w", padx=8)

    from tkinter import ttk
    import time as _time
    bar = ttk.Progressbar(root, maximum=100)
    bar.pack(fill="x", padx=8, pady=(8, 0))
    bar_label = tk.Label(root, text="", anchor="w")
    bar_label.pack(fill="x", padx=8)
    start_time = [None]

    def show_progress(frac, stage):
        frac = max(0.0, min(1.0, frac))
        bar["value"] = frac * 100
        elapsed = _time.time() - start_time[0] if start_time[0] else 0
        if frac > 0.02:
            eta = elapsed / frac - elapsed
            bar_label.config(text=f"{stage}… {frac*100:.0f}%"
                                  f"（経過 {elapsed:.0f}秒 / 残り約 {eta:.0f}秒）")
        else:
            bar_label.config(text=f"{stage}… {frac*100:.0f}%（経過 {elapsed:.0f}秒）")

    log_box = scrolledtext.ScrolledText(root, height=18)
    log_box.pack(fill="both", expand=True, padx=8, pady=8)

    def log(msg):
        log_box.insert("end", str(msg) + "\n")
        log_box.see("end")
        root.update_idletasks()

    def confirm_retry(got, failed):
        import threading
        result = {}
        done = threading.Event()
        def ask():
            from tkinter import messagebox
            reasons = "\n".join(f"・{ecu}: {reason}" for ecu, reason in failed)
            result["yes"] = messagebox.askyesno(
                "参照データの再取得",
                f"参照ROMを{got}件取得しましたが、{len(failed)}件を取得できませんでした。\n"
                f"{reasons}\n\n"
                "再取得しますか？\n"
                "参照ROMが多いほど生成の精度が上がりますが、必須ではありません。"
                "「いいえ」を選ぶと、取得済みの参照データだけで生成を続けます。")
            done.set()
        root.after(0, ask)
        done.wait()
        return result.get("yes", False)

    def start():
        if not rom_var.get():
            messagebox.showwarning("確認", "対象ROMを選んでください")
            return
        btn.config(state="disabled")
        import time as _time
        start_time[0] = _time.time()
        bar["value"] = 0

        def work():
            try:
                run_generate(rom_var.get(), ref_var.get(), out_var.get(),
                             top_n=top_var.get(), log=lambda m: root.after(0, log, m),
                             download_reference=dl_var.get(),
                             progress=lambda f, st: root.after(0, show_progress, f, st),
                             confirm_retry=confirm_retry)
                root.after(0, show_progress, 1.0, "完了")
                root.after(0, log, "完了しました。")
            except Exception as e:
                root.after(0, log, f"エラー: {e}")
            finally:
                root.after(0, lambda: btn.config(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    btn = tk.Button(root, text="定義ファイルを生成", command=start, height=2)
    btn.pack(fill="x", padx=8, pady=4)
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description="EcuFlash定義ファイル生成ツール")
    ap.add_argument("rom", nargs="?", help="対象ROMファイル (.hex/.bin)")
    ap.add_argument("--reference", default=DEFAULT_REF, help="参照データフォルダ")
    ap.add_argument("--out", default=os.path.join(APP_DIR, "output"), help="出力フォルダ")
    ap.add_argument("--top", type=int, default=5, help="投票に使う参照ROM数")
    args = ap.parse_args()
    if args.rom:
        def cli_confirm(got, failed):
            print(f"参照ROMを{got}件取得しましたが、{len(failed)}件を取得できませんでした。")
            for ecu, reason in failed:
                print(f"・{ecu}: {reason}")
            print("参照ROMが多いほど生成の精度が上がりますが、必須ではありません。")
            return input("再取得しますか？ [y/N] ").strip().lower() == "y"
        run_generate(args.rom, args.reference, args.out, top_n=args.top,
                     confirm_retry=cli_confirm)
    else:
        gui()


if __name__ == "__main__":
    main()
