# aperture-recover

RAW ファイルから光量を測定し、ISO・シャッタースピードからオールドレンズで記録されない絞り値を逆算するCLI。

## 前提条件

- Python 3.10+
- [ExifTool](https://exiftool.org/) がインストール済みであること

```bash
# macOS
brew install exiftool

# Debian/Ubuntu
sudo apt install libimage-exiftool-perl
```

## インストール

```bash
git clone <repository-url>
cd aperture-recover
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## 使い方

```bash
# 単一ファイル
aperture-recover IMG_0001.NEF

# ディレクトリ（再帰）
aperture-recover ./photos --recursive

# CSV出力をファイルに保存
aperture-recover ./photos -f csv -o results.csv

# 中央20%のROIでグリーンチャンネル統計
aperture-recover IMG_0001.NEF --roi center:0.2x0.2

# デバッグ情報付き
aperture-recover IMG_0001.NEF --debug-dump --log-level debug
```

### オプション

| オプション | デフォルト | 説明 |
|---|---|---|
| `--recursive`, `-r` | False | ディレクトリの再帰走査 |
| `--glob`, `-g` | 主要RAW拡張子 | ファイルフィルタ (例: `*.nef`) |
| `--roi` | `center:0.2x0.2` | 測定領域: `full`, `center:WxH`, `x,y,w,h` |
| `--channel`, `-c` | `green` | 統計チャンネル: `green` / `all` |
| `--format`, `-f` | `jsonl` | 出力形式: `jsonl` / `csv` |
| `--out`, `-o` | stdout | 出力ファイルパス |
| `--log-level` | `warn` | ログレベル: `debug` / `info` / `warn` |
| `--debug-dump` | False | 診断情報を stderr に出力 |

### 出力フィールド

| フィールド | 説明 |
|---|---|
| `file` | 入力RAWファイルパス |
| `camera_id` | カメラ識別子 (Make:Model) |
| `iso` | ISO感度 |
| `shutter_s` | シャッタースピード (秒) |
| `raw_metric_q50` | 正規化グリーンチャンネル中央値 |
| `raw_metric_q99` | 正規化グリーンチャンネル99パーセンタイル |
| `clip_rate` | 飽和ピクセル比率 |
| `lv_ev100_est` | 推定LV (EV100相当) |
| `aperture_t_est` | 推定絞り値 (1/3段丸め) |
| `headroom_stops_p99` | ハイライト余裕 (ストップ) |
| `confidence_score` | 推定信頼度 (0.0-1.0) |
| `warnings` | 警告リスト |

## アルゴリズム概要

1. ExifTool で ISO・シャッタースピードを抽出
2. rawpy で RAW ピクセルを読み取り、黒レベル補正・白レベル正規化
3. グリーンチャンネルの統計量 (中央値 q50) を計算
4. ヒューリスティクスで LV を推定: `LV = -log2(t) - log2(ISO/100) + log2(q50/0.18)`
5. 絞り逆算: `N = sqrt(t * ISO/100 * 2^LV)` (1/3段に丸め)

### 制限事項

- MVP版はキャリブレーションなしのヒューリスティクス推定（信頼度上限 0.7）
- シーンの中央値が18%グレーに対応するという仮定に依存
- T値（透過率）補正は未実装
- 精度向上にはキャリブレーション機能の追加が必要（将来版で対応予定）

## テスト

```bash
pytest
```

## ライセンス

依存ライブラリのライセンス:
- rawpy: MIT
- LibRaw: LGPL 2.1 / CDDL-1 (dual)
- ExifTool: Artistic License / GPL
- PyExifTool: GPL v3+
