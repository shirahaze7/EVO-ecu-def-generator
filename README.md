# EcuFlash定義ファイル生成ツール / EcuFlash Definition Generator

ランサーエボリューションX（CZ4A）のROMを読み込み、既知のROM＋定義ファイルの
ペア（参照データ）からアドレスを移植して、EcuFlash用の定義XMLを生成する
Windows GUIツールです。

A Windows GUI tool that reads a Lancer Evolution X (CZ4A) ROM and generates
an EcuFlash definition XML by porting table addresses from known ROM +
definition reference pairs.

## 使い方 / Usage

### exe版（推奨）

1. [Releases](../../releases) から `EcuDefGenerator.exe` をダウンロード
2. exeを起動し、対象ROM（EcuFlashで吸い出した .hex / .bin）を選ぶ
3. 「定義ファイルを生成」を押す。初回は参照データを自動ダウンロードします
4. `output/` に `<ECU ID>.xml`、`<ECU ID>_report.csv`、`evo10base.xml` が出ます
5. XML 2ファイルをEcuFlashの `rommetadata\mitsubishi\evo` にコピー

### Python版

```
python app.py            # GUI
python app.py ROM.bin    # CLI
```

## 仕組み / How it works

1. ROM内のECU ID（0x5002a）を自動判定
2. 参照ペアから類似度の高いROMを選ぶ
3. バイト列アンカー照合で領域ごとのアドレスずれを推定
4. テーブルごとに候補位置を検索し、上位5参照ROMの投票でアドレスを決定
5. テーブルごとに信頼度（high/medium/low）を付け、レポートCSVに出力

## 精度 / Accuracy

- 近縁ROMがある場合（例: 52360018 → 52360022）: ほぼ全テーブルが正解と一致
- 参照データ内での交差検証: 共通テーブルの約89〜100%
  （離れた市場・年式ほど下がります）

## 注意 / Disclaimer

- 生成された定義は自動推定です。信頼度lowのテーブルはレポートで確認し、
  EcuFlash上で軸（Load/RPM等）の値が妥当な範囲か必ず目視確認してください
- 実車への書き込み安全性は保証しません。自己責任でお願いします
- 参照データ（ROM・定義XML）はこのリポジトリに含まれません。
  初回実行時にコミュニティ公開資料から自動取得します

## 参照データを増やす / Adding reference pairs

`reference/rom/` にROM（ファイル名先頭8桁がECU ID）、
`reference/xml/` に対応する定義XMLを置くだけで参照ペアとして使われます。

## ライセンス / License

MIT
