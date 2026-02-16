# RAWから光量を測定し絞り値を逆算して記録するCLI技術レポート

## エグゼクティブサマリ

本レポートは「オールドレンズ（絞り値がボディに記録されない）で撮影したRAWファイルから、RAW画素値を用いて光量（露光量/EV/ラティチュード）を推定し、与えられたISOとシャッタースピードから“理論的な絞り値”を逆算してログ化するCLI」を、実務で成立する粒度まで分解し、設計・実装・校正・検証の指針を提示する。

結論として、**RAW単体から絞り値を一意に逆算することは原理的に必ずしも可能ではない**（被写体輝度・反射率・照明条件・レンズ透過率などが同時に効くため）一方、次のいずれかを導入すれば実用化できる。

- **校正（キャリブレーション）を前提に「RAW輝度統計 → EV（またはLV=EV100相当）」の写像を推定**し、そこから絞りを求める（最も堅牢）。ISO感度の定義が複数ある点（SOS/REI等）を理解し、カメラ×ISOごとに補正を持つのが現実的。citeturn14view0turn19view2turn3search1  
- **基準物（18%グレーカード等）をフレーム内に入れる／撮影セッションごとに基準ショットを撮る**ことで、シーンの不確定要素を潰して絞り推定の条件を満たす。ISO感度評価（SOSなど）は18%反射率パッチに基づくことが多く、校正設計と整合しやすい。citeturn19view2turn14view0  
- **レンズ透過率（T値補正）を別途推定・保持**し、推定される“実効絞り”をT値として扱ったうえで公称f値へ戻す（透過率は経年・コーティングで変動しうる）。T値は「f値を透過率の平方根で割る」定義であり、実レンズではT>Fになる。citeturn30view0  

実装は、RAW展開は **entity["company","LibRaw LLC","raw decoder library"]**（多くのRAW形式をカバーし、黒レベル・ホワイトレベルなど処理に必要な情報を統一的に取り出せる）citeturn23search0turn23search3turn6view1、Pythonならそのラッパであるrawpyが現実解である。rawpyはRAW配列、可視領域RAW、ブラックレベル（チャンネル別）、飽和レベル（ホワイトレベル）などをAPIで提供する。citeturn22view0turn19view1  
メタデータ抽出は **entity["organization","ExifTool","metadata cli"]** が最も実務的で、JSON/CSV出力、丸め抑制（-n）、長大バッチ向けの`-stay_open`による起動オーバヘッド回避まで公式に提供される。citeturn28view0turn29view0turn18view0  

最後に、RAW仕様はメーカーごとの独自形式が多く互換性問題が継続しており（DNGは標準化の試みだが全面普及していない）、CLIは“仕様変更/新機種”を前提に依存ライブラリ更新と回帰テストを設計に含める必要がある。citeturn23news35turn23search0  

## 目的と入力データ要件

目的は次の3点に分離すると設計が破綻しにくい。

1) **RAWから「線形な光量指標」を取り出す**（黒レベル補正・飽和点・非線形域の排除を含む）citeturn10view1turn21view0turn20view0turn22view0  
2) **その光量指標をEV（またはLV=EV100相当）へ写像する**（校正モデル＝カメラ依存）citeturn19view2turn14view0turn3search1  
3) **ISO・シャッタースピードから絞り値（T値→必要ならf値）を逆算し、記録・出力する**citeturn6view0turn3search0turn30view0  

### 対応RAWフォーマット

要件上は「制約なし」としつつ、実装はデコーダ依存になるため、現実の制約を明記する。

- **LibRawはCRW/CR2、NEF、RAF、DNG等を含む“事実上ほぼ全RAW形式”を対象**とし、RAW変換に必要なデータ取得へ注力している。citeturn23search0turn23search3  
- したがってCLIの（初期）対応フォーマットは **LibRaw/rawpyが読み出せるもの**を範囲とし、ユーザ未指定のフォーマットは「制約なし（ただしデコーダが読める範囲）」と明記するのが妥当。citeturn23search0turn19view1  

（参考）RAW形式はメーカー独自が多く、編集ソフト側の追随が常に必要という状況は今後も続く見込みで、ここが“運用コスト”になる。citeturn23news35  

### 取得すべきメタデータ（ExifTool想定）

最低限、逆算とログ整合に必要なものを「必須」「推奨」「任意」に分類する。

- 必須  
  - ISO（ISO設定値）  
  - 露出時間（ExposureTime）またはシャッタースピード（ShutterSpeedValue）  
- 推奨  
  - 露出補正、測光モード、ホワイトバランス（推定の信頼度に影響）  
  - “撮影感度タグ”まわり（StandardOutputSensitivity / RecommendedExposureIndex / ISOSpeed等）  
- 任意（存在すれば精度と説明責任が上がる）  
  - BrightnessValue（APEX系）、MakerNotes由来のより正確な露出値  
  - レンズ情報（焦点距離、レンズ識別、T補正に使う）  

ExifToolはシャッター・絞り情報が複数箇所にあり微妙に違うこと、丸めやAPEX値の丸め誤差、MakerNotesの方が正確な場合があることを明示している。citeturn18view0  
また、ExifToolのCompositeタグ`LightValue`は「絞り・シャッター・ISOから計算しISO100正規化したLV（EVに近い）」の形式を公式に記述している。citeturn6view0  

## RAW光量測定の技術的背景と数式

RAWから「光量」を得る工程は、“RAW値を線形参照値へ正規化する”工程と、“正規化値から統計量を取り露光指標にする”工程に分けると議論が明確になる。

### 線形化・ブラックレベル・リスケール・クリップ

RAW値はそのまま使うべきではなく、少なくとも **黒レベル（オフセット）除去と飽和点の定義**が必要になる。DNG仕様はこの正規化（linear reference values）を明確にモデル化しており、工程は **Linearization → Black Subtraction → Rescaling → Clipping** の順だと記述している。citeturn10view1  

- BlackLevelは「ゼロ光（熱黒/黒電流）に相当するエンコードレベル」を繰り返しパターンで持ちうる。citeturn21view0  
- WhiteLevelは「RAWサンプルが完全飽和となるエンコードレベル」であり、センサー非線形化またはADCクリップが原因になりうる。citeturn20view0  

実装上は、rawpyが **可視領域RAW配列**と **チャンネル別黒レベル**、**ホワイトレベル（飽和）**を提供するため、DNGモデルに近い処理が組める。citeturn22view0  

#### 正規化の推奨式

Bayer RAW（2D配列）の画素 \(p\) が色チャンネル \(c\in\{0,1,2,3\}\) に属するとき、黒レベル \(b_c\)、飽和レベル \(w_c\) を用いて

\[
x = \mathrm{clip}\left(\frac{p - b_c}{w_c - b_c},\,0,\,1\right)
\]

を「線形参照値（0〜1）」として扱う。DNG仕様の“黒差し引き→0〜1へリスケール→クリップ”の考え方と一致する。citeturn10view1turn20view0turn22view0  

注意点として、LibRawは黒レベルが「カメラにより0の場合（すでに差し引かれている等）」「展開時に計算される」「RAWから読む」「ハードコード」のいずれもありうると述べ、さらにチャンネル別補正やパターン補正も構造体として持つ。citeturn6view1  
したがってCLIは **“黒レベルが0でも驚かない”**、**チャンネル別黒補正がある前提で処理する**のが堅い。citeturn6view1turn22view0  

### 非線形域（ハイライト近傍）の扱いと線形レンジ推定

センサーは飽和近傍で“予測困難な非線形”が出る場合があり、DNGの`LinearResponseLimit`は「エンコードレンジのうち、どの比率から上で有意な非線形になり得るか」を表す。citeturn10view2  

そこで実装は、可能なら線形上限を

\[
w^{(\mathrm{lin})}_c = b_c + \alpha \cdot (w_c - b_c)
\]

（\(\alpha\)=LinearResponseLimit、なければ保守的に0.95〜0.98など）として、統計計算から **線形域を外れうる画素（例：\(p>w_c^{(\mathrm{lin})}\)）を除外**するのが良い。`LinearResponseLimit`が存在しない非DNGでも、同様の“飽和近傍排除”は安全側に働く。citeturn10view2turn20view0turn22view0  

さらに重要な現場知見として、**EXIF由来の黒レベルや最大値は“完全には信用できない”**。Imatestは「黒レベルオフセットと飽和レベルはEXIFに含まれることが多いが信頼しきれず、実値が異なる場合がある」とし、実測DNがEXIF最大値を上回る例を挙げて“trust but verify”を推奨している。citeturn31view0  
よってCLIは、推定結果に **“飽和/黒レベルの妥当性チェック（最大DN観測、負値発生、クリップ率）”**を組み込み、信頼度スコアへ反映するのが合理的である。citeturn31view0turn22view0  

### 露光量指標（RAW統計）とラティチュード推定

RAWの「光量」を1枚から数値化するには、シーン内容に頑健な統計量が必要になる。推奨は以下の形である。

- **チャンネル選択**：Bayerでは各画素がR/G/BいずれかのCFAに対応し（典型例RGGB）、配列位置と色のマッピングが重要である。citeturn31view0turn22view0  
  実務上、露光指標は **Green系画素（2系統ある場合もある）**の統計に寄せると色依存が減りやすい（rawpyは色インデックス配列`raw_colors`を提供）。citeturn22view0turn31view0  

- **統計量**：  
  - 中央値 \(q_{0.50}\)（中間調代表）  
  - 上位分位 \(q_{0.95}, q_{0.99}\)（ハイライト寄り、頭打ち検知）  
  を、正規化値 \(x\)（0〜1）上で計算する。

- **ハイライト側ラティチュード（頭上余裕）**：  
\[
\text{Headroom}_{p} = \log_2\left(\frac{1}{q_p}\right)
\]
（例：\(p=0.99\)）  
これは「飽和まで何ストップ残っているか」の近似になる。DNGが“1.0を最大有効値”として定義する枠組みと整合する。citeturn10view1  

- **シャドウ側ラティチュード（ノイズ床）**：  
1枚RAWから厳密推定は難しいため、CLIは“推定”と“校正による確定”を分ける。  
  - 推定：暗部分位の標準偏差やMADでノイズ床近似  
  - 校正：暗室ダークフレームとフラットフィールドを用意してISO別のノイズモデルを確定（推奨）  
Imatestは黒レベルオフセット未除去がSNR/ダイナミックレンジ推定を誤らせること、ノイズ/ダイナミックレンジ評価には適切な黒・飽和設定が必要なことを詳述している。citeturn31view0  

## 露出計算式と絞り逆算手順

### EV・LV（EV100相当）とISO/シャッター/絞りの関係

Exposure Value（EV）は、f値 \(N\) と露光時間 \(t\) に対し

\[
\mathrm{EV}=\log_2\left(\frac{N^2}{t}\right)
\]

で定義される。citeturn3search0  

ExifToolはCompositeタグ`LightValue`（LV）について、次を明示している：

\[
\mathrm{LV} = 2\log_2(N) - \log_2(t) - \log_2(\mathrm{ISO}/100)
\]

（ISO100に正規化されたEVに近い量）citeturn6view0  

これを用いると、**LVが得られれば絞りは解析的に逆算**できる：

\[
N=\sqrt{t\cdot(\mathrm{ISO}/100)\cdot 2^{\mathrm{LV}}}
\]

ここで重要なのは、あなたのCLIが“RAWから推定する量”を **LV（またはEV100相当）**として定義し直すと、逆算が単純になり、出力仕様も明確になる点である。citeturn6view0turn3search0  

### 丸め規則（1/3段刻み等）

オールドレンズの絞りリング表記は、一般にフル/ハーフ/1/3段の指標であるため、推定値 \(N\) は段刻みへ丸める必要がある。  
1段は「光量×1/2」なので \(N\) は \(\sqrt{2}\) 倍、1/3段なら \(2^{1/6}\) 倍刻みになる。EVスケールが2進（1EV=1ストップ）である点はEV概念の基本である。citeturn3search0  

実装としては、

\[
k = \mathrm{round}\left(6\log_2(N)\right),\quad N_\mathrm{rounded}=2^{k/6}
\]

（=1/3段）などが扱いやすい。

### T値補正（実効絞りと公称f値）

T-stop（透過絞り）は、レンズ透過率 \(\tau\) を考慮した「センサーへ届く実光量」で、ソニーの解説は

\[
T = \frac{N}{\sqrt{\tau}}
\]

と定義している（透過率75%のf/2.0ならT≈2.3など）。また実レンズでは \(\tau<1\) のため常に \(T>N\) になる。citeturn30view0  

本CLIでRAWから推定されるのは、物理的には **“透過を含んだ実効絞り（T相当）”**になりやすい。従って出力項目は

- `aperture_t_est`（実効、T相当）
- `aperture_f_est`（透過率補正後、公称f相当：\(\tau\)が分かる場合のみ）

を分けるのが厳密である。citeturn30view0  

#### 透過率（補正係数）の推定方法

一般的なオールドレンズとして、透過率はコーティング、ガラス枚数、黄変・曇り等で低下し得る（よって “レンズ固有の未知パラメータ” として扱うのが安全）。T定義式から、透過損失のストップ量は

\[
\Delta_\tau = \log_2\left(\frac{1}{\tau}\right)
\]

で表せる（\(\tau=0.8\)なら約0.32EV分の損失）。citeturn30view0  

推定手段は実務的に3系統に整理できる。

1) **実測（推奨）**：均一ターゲット（グレーカード/フラット光）を同一構図で撮影し、基準レンズ（透過の分かるレンズ、または近代レンズ）とのRAW正規化統計を比較して\(\tau\)を推定。  
2) **文献値**：シネレンズ等でT値公表がある場合は採用（ただし個体差が残る）。citeturn30view0  
3) **経験則**：コーティング世代・レンズ構成枚数で事前分布を置き、推定値に不確かさを付与（信頼度スコアに反映）。  

## アルゴリズム設計とCLIアーキテクチャ

### 処理フロー（mermaid）

```mermaid
flowchart TD
  A[入力: RAWファイル/ディレクトリ] --> B[Exif抽出: ISO, ExposureTime ほか]
  B --> C[RAW展開: raw array, CFA配列, black/white level取得]
  C --> D[前処理: 可視領域抽出, チャンネル選択(G中心), 黒差し引き]
  D --> E[正規化: (p-b)/(w-b), 0..1へclip]
  E --> F[統計: q50,q95,q99, クリップ率, 暗部ノイズ指標]
  F --> G{校正モデルあり?}
  G -- Yes --> H[LV推定: model(x, ISO, cam_id...)]
  G -- No --> I[LV推定: 既定ヒューリスティクス/不確かさ大]
  H --> J[絞り逆算: N = sqrt(t*ISO/100*2^LV)]
  I --> J
  J --> K[T補正: tauがあれば f値へ]
  K --> L[信頼度算出: クリップ率/ノイズ/モデル適用状況]
  L --> M[出力: CSV/JSON + ログ]
```

### 実装指針（推奨言語・主要ライブラリ）

- 推奨言語：**Python（初期実装）→必要に応じてC++/Rustで最適化**  
  - PythonはrawpyがNumPy配列としてRAWを扱えるため、統計計算とバッチ処理が実装しやすい。citeturn22view0turn19view1  

- RAW読み取り  
  - LibRaw：多様なRAW形式と、黒レベル・ホワイトバランス等の“RAW処理に必要なメタデータ”を統一APIで提供する。citeturn23search0turn23search3turn6view1  
  - rawpy：RawPyクラスが`raw_image_visible`、`raw_colors_visible`、`black_level_per_channel`、`white_level`などを持つ。citeturn22view0  

- EXIF/メタデータ  
  - ExifTool：JSON出力（-j）、CSV出力/入力（-csv）、丸め抑制（-n）、バッチ高速化（-stay_open）などが公式に整備されている。citeturn28view0turn29view0turn18view0  
  - ExifToolは露出値が複数タグに存在し丸め誤差が出るので、`-n`＋MakerNotes優先などの方針が必要。citeturn18view0  

#### ライセンス・配布上の注意

- rawpyはMITライセンス。citeturn2search1turn2search5  
- LibRawはLGPL 2.1 と CDDL-1 のデュアルライセンスである旨が公式に述べられている。citeturn2search4turn2search27turn2search0  
- ExifToolはPerlと同条件（Artistic LicenseまたはGPL）で再配布・改変可能と明記されている。citeturn2search6  
- dcraw系はGPL色が強く、再配布条件が厳しい場合があるため、CLIをクローズド寄りで配布するならrawpy/LibRaw中心の方が扱いやすい。citeturn2search3turn2search34  

### CLI設計（引数・出力・ログ・バッチ）

以下は現場で使える最小構成（MVP）と拡張余地。

- 入力  
  - `--input`：ファイル/ディレクトリ  
  - `--recursive`：再帰走査  
  - `--glob`：拡張子フィルタ（例：CR2/NEF/ARW/DNG…）  
- メタ抽出  
  - `--exiftool`：ExifToolパス  
  - `--exif-json`：ExifTool `-j`を利用（推奨）。ExifToolはJSON出力仕様を詳細に定義している。citeturn28view0  
  - `--stay-open`：大量ファイル時にExifToolの起動オーバヘッドを避ける。手順が公式に定義されている。citeturn29view0  
- RAW光量推定  
  - `--roi`：`center:0.2x0.2` / `full` / `x,y,w,h`  
  - `--channel`：`green`（既定）/`all`  
  - `--stat`：`median` / `mean` / `p95` など  
- 校正  
  - `--calib`：校正モデルJSON（カメラID・ISO別係数、レンズ透過率など）  
  - `--calib-mode`：`graycard` / `train-from-known`（既知絞りデータから学習）  
- 出力  
  - `--out`：ファイルパス  
  - `--format`：`jsonl`（推奨）/`csv`  
  - `--sidecar`：推定絞りをXMPサイドカーへ書く（RAW実体を書き換えない方針）  
    - ExifToolはXMPファイル生成例（`-o %d%f.xmp`）を公式に提示している。citeturn25view0  
- ログ  
  - `--log-level`、`--debug-dump`（黒/白レベル、最大DN、クリップ率などの診断値吐き出し）

### 擬似コード（コア処理）

```pseudo
function process_one(raw_path, calib):
    meta = exiftool_json(raw_path, numeric=true)  // -j -n
    ISO  = meta["ISO"] or meta["RecommendedExposureIndex"] or ...
    t    = meta["ExposureTime"] (sec) or apex_to_time(meta["ShutterSpeedValue"])
    cam_id = meta["Make"] + ":" + meta["Model"]

    raw = rawpy.imread(raw_path)
    img = raw.raw_image_visible
    cfa = raw.raw_colors_visible
    bpc = raw.black_level_per_channel         // length 4
    w   = raw.white_level
    wpc = raw.camera_white_level_per_channel  // if exists, prefer for per-channel

    (roi_img, roi_cfa) = crop_roi(img, cfa, user_roi)

    values = []
    clipped = 0
    for each pixel p at (y,x) in roi_img:
        c = roi_cfa[y,x]
        if use_green_only and not is_green(c): continue

        b = bpc[c]
        ww = (wpc[c] if wpc exists else w)
        x = (p - b) / (ww - b)
        if x >= 1: clipped += 1
        x = clamp(x, 0, 1)
        if x <= linear_limit:   // e.g., 0.98 or from DNG LinearResponseLimit
            values.append(x)

    q50 = percentile(values, 50)
    q95 = percentile(values, 95)
    q99 = percentile(values, 99)
    clip_rate = clipped / count_considered_pixels

    // exposure metric (example):
    m = q50
    // LV estimation:
    LV = estimate_LV(m, ISO, cam_id, calib)   // calibration model
    // aperture solve:
    N_t = sqrt(t * (ISO/100) * 2^LV)

    tau = calib.lens_tau(meta["LensModel"] or user_lens_id)  // optional
    N_f = (N_t * sqrt(tau)) if tau else null

    score = confidence(clip_rate, q99, noise_proxy, calib_present, ...)
    return record(raw_path, ISO, t, m, LV, N_t, N_f, tau, score, diagnostics)
```

## 校正と検証計画

本CLIの精度は「RAW→LV推定モデル」と「T補正（透過率）」に支配される。ISO感度にはSOS/REI等があり、カメラ側のEI設定はアナログゲインを変えてノイズと飽和挙動を変えるため、ISO別校正が必要になる。citeturn19view2turn14view0turn3search1  

image_group{"layout":"carousel","aspect_ratio":"16:9","query":["18% gray card photography setup","colorchecker chart studio lighting","flat field photography lens vignetting test"],"num_per_query":1}

### 必要なキャリブレーションデータ

- **18%グレーカード**  
  ISO感度評価や露出基準に18%反射率グレーが使われる文脈があり、校正設計と整合しやすい。citeturn19view2  
- **ダークフレーム（レンズキャップ、各ISO）**  
  黒レベルオフセット未除去がSNRやダイナミックレンジ推定を誤らせるため、黒/ノイズ床の把握が重要。citeturn31view0  
- **フラットフィールド（均一面、各絞り）**  
  周辺減光・センサーむらをモデル化し、ROI統計のバイアスを減らす。  
- **既知露出の教師データ**  
  近代レンズ（絞り値が記録される）で撮影し、ExifToolのLightValue式（ISO100正規化LV）を“教師”にしてRAW統計→LV回帰を学習する。citeturn6view0turn18view0  

### 評価指標

- 絞り推定誤差：  
  - \( \Delta_\mathrm{stop} = 2\log_2(N_\mathrm{est}/N_\mathrm{true}) \)（ストップ換算）  
- LV推定誤差：MAE/RMSE（EV単位）  
- 再現性：同条件反復の標準偏差  
- 失敗検知：クリップ率上昇、黒差し引き後の負値比率など（EXIF値が怪しいケースのフラグ）。citeturn31view0turn20view0turn22view0  

### サンプルテストケース（期待結果）

| ケース | 撮影条件（例） | 校正状態 | 期待される挙動（例） | 合格基準例 |
|---|---|---|---|---|
| グレーカード基準ショット | 18%グレーがフレーム中央、均一照明 | あり（graycard） | `LV_est`が安定し、`aperture_t_est`が真値近傍 | 絞り誤差 ≤ 1/3 stop |
| ハイライト飽和 | 白飛び多数、`clip_rate`大 | あり | クリップ率増大→信頼度低下、推定値に警告 | `confidence_score`が閾値未満でwarn |
| 暗部ノイズ支配 | 低照度・高ISO | あり（ISO別） | ノイズ代理指標↑、LV推定分散↑ | LV RMSEがISO依存モデルで改善 |
| 透過率補正あり | 同一絞りでもレンズ違い | τ推定済 | `aperture_f_est`がレンズ間で整合 | レンズ間の系統差がτ補正で縮小 |
| EXIF不整合 | ExposureTimeとShutterSpeedValueがズレ | あり | ExifTool推奨通りMakerNotes/`-n`優先、ログに差分記録 | 差分が出力に残る |

（備考）Exifの“感度タグ”として、StandardOutputSensitivityやRecommendedExposureIndex等が規定され、ISO 12232と結び付く。citeturn34view3turn14view0turn3search1  

## 出力フォーマット設計と例

### フィールド設計

ExifToolはCSV/JSONのエクスポート/インポート仕様を公式に定義しており、CSVは1行目にタグ名（列名）を置く形式、JSONは`-j`で出力できる。citeturn28view0  
本CLIは「推定結果＋診断＋信頼度」を重視し、JSONL（1行1JSON）を主、CSVは要約用途とするのが実務的である。

| フィールド | 型 | 説明 |
|---|---:|---|
| file | string | 入力RAWパス |
| camera_id | string | Make/Model等 |
| iso | number | ISO（採用した値） |
| shutter_s | number | 露出時間（秒） |
| raw_metric_q50 | number | 正規化RAW統計（例：Greenの中央値） |
| raw_metric_q99 | number | 正規化RAW統計（例：上位99%） |
| clip_rate | number | 飽和（または閾値超え）比率 |
| lv_ev100_est | number | 推定LV（EV100相当） |
| aperture_t_est | number | 推定実効絞り（T相当） |
| lens_tau | number/null | 推定透過率（あれば） |
| aperture_f_est | number/null | 推定公称f値（τがある場合） |
| headroom_stops_p99 | number | ハイライト余裕（stop） |
| confidence_score | number | 0〜1（推定信頼度） |
| warnings | array[string] | 例：EXIF不整合、クリップ過多、黒レベル異常など |

### CSV出力例

```csv
file,iso,shutter_s,raw_metric_q50,lv_ev100_est,aperture_t_est,lens_tau,aperture_f_est,clip_rate,confidence_score
IMG_0001.NEF,400,0.005,0.182,10.7,4.0,0.82,3.6,0.001,0.92
IMG_0002.NEF,400,0.005,0.070,12.1,5.6,, ,0.080,0.35
```

### JSONL出力例

```json
{"file":"IMG_0001.NEF","camera_id":"Nikon:D850","iso":400,"shutter_s":0.005,"raw_metric_q50":0.182,"raw_metric_q99":0.940,"clip_rate":0.001,"lv_ev100_est":10.7,"aperture_t_est":4.02,"lens_tau":0.82,"aperture_f_est":3.64,"headroom_stops_p99":0.09,"confidence_score":0.92,"warnings":[]}
{"file":"IMG_0002.NEF","camera_id":"Nikon:D850","iso":400,"shutter_s":0.005,"raw_metric_q50":0.070,"raw_metric_q99":1.000,"clip_rate":0.080,"lv_ev100_est":12.1,"aperture_t_est":5.62,"lens_tau":null,"aperture_f_est":null,"headroom_stops_p99":0.00,"confidence_score":0.35,"warnings":["highlight_clipping_high","lv_est_unreliable"]}
```

## 実装上の注意点と未解決課題

### RAW非公開仕様と互換性

主要メーカーのRAWは独自形式で、互換性問題は継続しており、DNGのような共通仕様も全面的には採用されていない。CLIは“依存ライブラリ更新＋回帰試験”を運用要件に含める必要がある。citeturn23news35turn23search0  

### 黒レベル・飽和点の不確かさ

- DNGは黒レベルとホワイトレベルを明確に定義するが、一般RAWではメタデータが不完全・不正確な場合があり得る。citeturn20view0turn21view0turn31view0  
- ImatestはEXIF値の不確かさを指摘し、実測で最大DNを検証する必要を示している。citeturn31view0  

このためCLIは、常に「観測最大DN」「負値比率」「クリップ率」等を診断として保存すべきである。

### ISOの意味（SOS/REI/EI）とモデル化の難しさ

ISO感度は単一の“物理量”ではなく、SOS（標準出力感度）とREI（推奨露光指数）などが並立し得る。CIPAの感度規格要約でも、SOSは物理測定、REIは画質評価に基づく推奨指標で概念が異なるとされる。citeturn14view0  
Imatestも感度測定が複数あり一貫しないこと、EI設定がアナログゲインを増やしノイズや飽和挙動に影響することを説明している。citeturn19view2  
このため「RAW輝度統計→LV」の校正は **カメラ×ISO（EI）×RAWデコーダ設定**に依存すると割り切る必要がある。

### 推奨される実験（段階的）

- 段階A：同一カメラ・ISO固定で、グレーカードROIのq50が露出に対し線形に動くか検証（黒差し引き・ホワイト正規化が正しいか確認）。citeturn10view1turn31view0  
- 段階B：ISOを振って、同一照明・同一絞りで“RAW指標がISOでどうスケールするか”を推定（EIの影響を吸収）。citeturn19view2turn31view0  
- 段階C：レンズ透過率τを推定し、T→F補正を入れたときにレンズ間系統差が減るか検証（T定義に整合）。citeturn30view0  

image_group{"layout":"carousel","aspect_ratio":"16:9","query":["vintage lens aperture ring close up","lens transmission T-stop cinema lens markings","camera raw histogram overlay exposure"],"num_per_query":1}