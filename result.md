# 台灣國民身分證地端離線 OCR 基準評測結果報告

本報告彙整台灣國民身分證（正面 5 欄、反面 6 欄）在純 CPU 地端離線環境下的三階段控制變數評測結果，涵蓋 **4 種邊界與欄位定位方法**、**5 種影像前處理策略** 與 **4 套繁體中文開源本地 OCR 引擎** 之量化指標、優缺點對照與適用場景建議。

> [!IMPORTANT]
> **真實個資遮罩與樣本數限制聲明**
> * 測試原圖 `Sample1(正面）.jpg` 與 `Sample2(反面）.jpg` 經確認為真實個人資料。本報告所有欄位示範與輸出皆經 `src/utils.py` 依欄位鍵強制遮罩（姓名保留姓氏、統一編號僅留前 2 碼、日期遮罩月日、住址僅留縣市鄉鎮市區），並通過 `python -m src.utils --scan-pii result.md --gt ground_truth.local.json` 全文明文外洩檢核。
> * 本次實體樣本僅有正反面各 1 張（`N=2`），搭配固定種子（`seed=42`）生成的 12 張合成壓力測試圖（旋轉 `+7°`/`-12°`、透視傾斜、局部反光貼片、模糊+低對比、雜亂淺色背景替換）。合成擾動可有效評估影像強健度，但無法完全替代多樣持卡人姓名、罕見繁體字、3 行長住址或卡片磨損的真實母體分布。

---

## 測試環境與執行設定

| 項目 | 實測規格 |
| :--- | :--- |
| **作業系統 / Python** | Windows / Python 3.11.9（獨立 `.venv`） |
| **CPU / GPU / 記憶體** | Intel Xeon Platinum 8370C（2 核心 / 4 執行緒）、無 GPU、16 GB RAM |
| **執行緒控管** | `OMP_NUM_THREADS=2`、`OMP_THREAD_LIMIT=2`、`MKL_NUM_THREADS=2`、`OPENBLAS_NUM_THREADS=2`、ORT `intra=2/inter=1`、`torch.set_num_threads(2)` |
| **引擎隔離方式** | Stage 3 將每套引擎的 `crop` 與 `full` 模式拆分為獨立短命子程序執行，各自量測冷啟動延遲與 Windows `peak_wset` |
| **離線權重** | RapidOCR (`ch_PP-OCRv4_det` + `chinese_cht_PP-OCRv3_rec`)、PaddleOCR 2.9.1 (`chinese_cht`)、Tesseract 5.5.4 (`tesserocr` + `tessdata_best` `chi_tra+eng`)、EasyOCR 1.7.2 (`craft_mlt_25k.pth` + `chinese.pth` `zh_tra_g1`) |
| **Tesseract 記憶體備註** | 本次實測採用 `tesserocr` 原生 C++ 程序內綁定（無外部 `tesseract.exe` 子行程），`peak_wset` 直接反映 Tesseract 真實記憶體佔用；若改用 `pytesseract` 呼叫外部 `tesseract.exe`，Python worker 的 `peak_wset` 將會低估總記憶體。 |

---

## Stage 1：4 種邊界與欄位定位方法比較（固定原圖 BGR + RapidOCR）

| 定位方法 | Clean 定位率 | Stress 定位率 | Clean 角點誤差 (px) | Stress 角點誤差 (px) | 中位定位耗時 (ms) | Clean Post-EM | Stress Post-EM | Stress Post-CER |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `contour_roi` | 100.0% | 83.3% | 0.0 | 5.5 | **24.0** | 27.3% | **24.2%** | 41.36% |
| `feature_homography_roi` | 100.0% | **100.0%** | N/A | **0.1** | 510.7 | N/A（模板洩漏） | 18.2% | **37.64%** |
| `dbnet_anchor` | 100.0% | 100.0% | N/A | N/A | 1025.0 | 18.2% | 9.1% | 61.51% |
| `hybrid_rectify_anchor` | 100.0% | 83.3% | 0.0 | 5.5 | 744.4 | 27.3% | 18.2% | 38.71% |

### 關鍵觀察
1. **`contour_roi` 速度領先 20–40 倍（24.0 ms）**：透過先做形態學開運算去除透明護貝反光條、再閉運算填補文字／相片空洞，在深色與一般背景（含旋轉、透視、反光、模糊）均能穩定抓到內卡四頂點（誤差 5.5 px），僅在「淺色木紋雜亂背景（`cluttered_bg`）」兩張圖上因卡片與背景亮度過近而觸發回退（故 Stress 定位率為 10/12 = 83.3%）。
2. **`feature_homography_roi`（AKAZE）幾何對齊最穩但存在同源特徵限制**：即使在淺色雜亂背景與透視傾斜下定位率仍達 100%（誤差 0.1 px），但須注意本 POC 模板源自同一張實體卡，合成圖仍存在部分同源特徵洩漏（Clean Baseline 已標記 `N/A` 不參與排名）；跨不同持卡人實戰時，因相片與文字筆畫不同，匹配點數會明顯下降。
3. **`hybrid_rectify_anchor` 改善 CER 但繼承外框偵測盲點**：校正後再依印刷標籤微調裁切框，使 Stress Post-CER 由 `41.36%` 降至 `38.71%`，但需額外付出 RapidOCR 標籤偵測時間（744.4 ms），且同樣受限於淺色背景外框偵測。
4. **`dbnet_anchor` 不做透視校正時對旋轉敏感**：未校正傾斜的卡片在旋轉 `+7°`/`-12°` 與透視變形下，軸對齊的錨點值域區間容易跨欄或漏接寬字距姓名，導致 Stress Post-EM 降至 9.1%。

---

## Stage 2：5 種影像前處理策略消融（固定 `contour_roi` + RapidOCR）

*(註：Stage 2 固定以 `RapidOCR` 篩選 Top-1 前處理策略，結果對其他引擎可能具引擎條件偏差，故於 Stage 3 另為 Tesseract 補做 `adaptive_binarize` 對照列。)*

| 前處理策略 | Clean Raw-EM | Clean Post-EM | Clean Post-CER | Stress Raw-EM | Stress Post-EM | Stress Post-CER |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `raw` | 27.3% | 27.3% | 37.18% | 19.7% | 24.2% | 41.36% |
| `clahe_lab` | 18.2% | 18.2% | 59.99% | 19.7% | 21.2% | 58.70% |
| `denoise_sharpen` | 27.3% | **36.4%** | **27.13%** | 18.2% | 24.2% | **38.37%** |
| `adaptive_binarize` | 9.1% | 9.1% | 72.23% | 9.1% | 12.1% | 64.02% |
| `field_chromatic` | 18.2% | 27.3% | 48.48% | **21.2%** | **25.8%** | 52.56% |

### 關鍵觀察
1. **`denoise_sharpen`（雙邊濾波 + 非銳化遮罩）綜合表現最佳**：在 Clean Baseline 上將 Post-EM 從 `27.3%` 提升至 `36.4%`、CER 從 `37.18%` 大幅降至 `27.13%`；主因是雙邊濾波平滑了細密的防偽浮雕底紋，而非銳化遮罩保留了繁體中文筆畫邊緣。
2. **`adaptive_binarize`（自適應二值化）在台灣身分證上造成嚴重反效果**：無論 Clean（9.1% EM / 72.23% CER）或 Stress（12.1% EM / 64.02% CER）皆墊底，原因是局部閾值會將防偽花紋與微縮字線（`THEREPUBLICOFCHINA...`）一併二值化為黑色雜點。
3. **`clahe_lab` 過度放大底紋對比**：雖然能提亮陰影，但同時強化了背景浮雕紋理，使 CER 惡化至近 60%。
4. **`field_chromatic`（依欄位分色）在壓力測試下 EM 最高（25.8%）**：特別對紅墨 `統一編號` 在反光與低對比下具正向增益，但單通道灰階化對一般黑墨中文欄的 CER 略遜於保留原色的 `denoise_sharpen`。

---

## Stage 3：4 套本地繁體中文 OCR 引擎評測

### Stage 3a：ROI 裁切模式（固定 `contour_roi`，單行跳過偵測、雙行 `address` 維持框內偵測）

| 引擎 / 前處理 | Clean Raw-EM | Clean Post-EM | Stress Post-EM | Stress Post-CER | 空白欄正確率 (Stress) | 校驗通過率 (Stress) | 冷啟動 (ms) | 熱推論 p50 / p95 (ms, N=14) | 峰值記憶體 `peak_wset` (MB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `rapidocr` (`denoise_sharpen`) | 27.3% | 36.4% | 24.2% | 38.37% | 83.3% | 37.5% | 640.2 | 650.5 / 1662.6 | 593.7 |
| `paddleocr` (`denoise_sharpen`) | 27.3% | 36.4% | 24.2% | 38.13% | 83.3% | 37.5% | 6518.6 | **174.8** / **653.3** | 552.9 |
| `tesseract` (`denoise_sharpen`) | 9.1% | 27.3% | 25.8% | 64.07% | 83.3% | 16.7% | **319.6** | 602.0 / 1149.1 | **159.1** |
| `easyocr` (`denoise_sharpen`) | **36.4%** | **72.7%** | **56.1%** | **24.83%** | **83.3%** | **62.5%** | 8164.6 | 2960.8 / 4738.9 | 907.5 |
| `tesseract` (`adaptive_binarize`) | 9.1% | 9.1% | 9.1% | 84.04% | 50.0% | 0.0% | 243.9 | 658.0 / 1241.8 | 154.4 |

### Stage 3b：全圖錨點模式（前處理 `denoise_sharpen`，`max_side=1600`，共用 `map_textboxes_to_fields()`）

| 引擎 | Clean Raw-EM | Clean Post-EM | Stress Post-EM | Stress Post-CER | 空白欄正確率 (Stress) | 校驗通過率 (Stress) | 冷啟動 (ms) | 熱推論 p50 / p95 (ms, N=14) | 峰值記憶體 `peak_wset` (MB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `rapidocr` | **36.4%** | **36.4%** | 33.3% | 49.09% | **50.0%** | **91.7%** | **728.1** | 922.3 / 1421.5 | **399.0** |
| `paddleocr` | 18.2% | 18.2% | 28.8% | 53.98% | 33.3% | **91.7%** | 5323.9 | **544.6** / **1375.0** | 1038.9 |
| `easyocr` | 27.3% | 27.3% | **34.8%** | **45.86%** | **50.0%** | 87.5% | 7264.3 | 10731.0 / 11924.1 | 2098.0 |

### Clean Baseline 遮罩後欄位輸出對照（ROI 模式，所有真實個資皆已強制遮罩）

| 欄位 | `rapidocr` (`denoise_sharpen`) | `paddleocr` (`denoise_sharpen`) | `tesseract` (`denoise_sharpen`) | `easyocr` (`denoise_sharpen`) | `tesseract` (`adaptive_binarize`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 姓名 (`name`) | 王○○○ [extracted] | 王○○○ [extracted] | F○○○ [extracted] | 王○○○ [extracted] | *(空)* [ocr_failed] |
| 出生年月日 (`birth_date`) | 美國7年多月○ [invalid] | 美國7年多月○ [invalid] | 人 [invalid] | **民國75年○月○日** [extracted] | *(空)* [ocr_failed] |
| 性別 (`gender`) | **男** [extracted] | **男** [extracted] | **男** [extracted] | **男** [extracted] | *(空)* [ocr_failed] |
| 統一編號 (`id_number`) | 電話********** [invalid] | 電話********** [invalid] | *(空)* [ocr_failed] | 1%********** [invalid] | *(空)* [ocr_failed] |
| 發證日期 (`issue_date`) | 民國13年○月○(高市換發 [invalid] | 民國13年○月○(高市換發 [invalid] | 0 [invalid] | **民國113年○月○日(高市)換發** [extracted] | *(空)* [ocr_failed] |
| 父 (`father`) | **王○○** [extracted] | **王○○** [extracted] | =○○○ [extracted] | **王○○** [extracted] | =○○○○ [extracted] |
| 母 (`mother`) | 財○○○○○○ [extracted] | 財○○○○○○ [extracted] | 塗○○○ [extracted] | 一○○○ [extracted] | *(空)* [ocr_failed] |
| 配偶 (`spouse`) | *(空)* [blank_on_card] | *(空)* [blank_on_card] | *(空)* [blank_on_card] | *(空)* [blank_on_card] | *(空)* [blank_on_card] |
| 役別 (`military_service`) | 常兵備役財 [extracted] | 常兵備役財 [extracted] | **常兵備役** [extracted] | **常兵備役** [extracted] | *(空)* [blank_on_card] |
| 出生地 (`birthplace`) | **臺灣省臺北縣** [extracted] | **臺灣省臺北縣** [extracted] | 臺灣首臺北縣 [extracted] | **臺灣省臺北縣** [extracted] | *(空)* [ocr_failed] |
| 住址 (`address`) | **屏東縣屏東市○○○○○○○○○○** [extracted] | **屏東縣屏東市○○○○○○○○○○** [extracted] | **屏東縣屏東市○○○○○○○○○○** [extracted] | **屏東縣屏東市○○○○○○○○○○** [extracted] | 屏東懸○○○○○○○○ [extracted] |

### 關鍵實測發現
1. **`EasyOCR`（`zh_tra_g1`）在 ROI 模式下繁體中文辨識準確率斷層領先（Clean 72.7% / Stress 56.1%）**：在 `birth_date`、`issue_date`（完整保留 `(高市)換發`）、`gender`、`father`、`spouse`、`military_service`、`birthplace`、`address` 皆穩定過關，且 CER 僅 24.83%；但若改跑全圖 CRAFT 偵測（Stage 3b），單張耗時暴增至 **10.7 秒** 且峰值記憶體飆升至 **2.1 GB**，證明 **ROI 裁切 + `recognize()` 跳過 CRAFT** 是純 CPU 發揮 EasyOCR 優勢的關鍵。
2. **`RapidOCR` 與 `PaddleOCR` 呈現「ROI 弱於緊密偵測框」的顯著反差**：
   * 在 Stage 3a ROI 模式下，兩者共用 `chinese_cht_PP-OCRv3_rec` 權重，因直接將帶寬邊與底紋的單欄 ROI 餵給 `det=False` 單行辨識頭，容易將紅墨 `統一編號` 或多餘留白誤認成中文雜字（校驗通過率僅 37.5%）。
   * 但在 Stage 3b 全圖模式下，DBNet 文字偵測器將紅墨 `統一編號` 與日期緊密框出後，兩者的**領域校驗通過率飆升至 91.7%**！且 **`PaddleOCR` 熱推論最快（ROI 174.8 ms / 全圖 544.6 ms）**，**`RapidOCR` 冷啟動最快（640 ms，比 PaddleOCR 快 10 倍）且全圖記憶體僅 399 MB**。
3. **`Tesseract 5.5` 記憶體最省（159 MB）但對防偽底紋高度敏感**：在 `denoise_sharpen` 下可辨識 `gender`、`military_service`、`address`，但整體 CER 達 64.07%；加上 `adaptive_binarize` 後幾乎全面失效（9.1% EM、0% 校驗通過），證實傳統二值化不適用於具複雜防偽底紋之台灣身分證。

---

## 優缺點綜合比對表

### 1. 邊界與欄位定位方法（4 種）

| 方法 | 優點 | 缺點 | 適用場景 |
| :--- | :--- | :--- | :--- |
| **`contour_roi`**（護貝感知 OpenCV 輪廓） | 極快（24 ms）、零模型依賴、對深色背景與護貝反光分離佳 | 遇淺色／低對比背景（如白桌、淺木紋）易失效 | 背景對比明確的掃描件、翻拍件或高吞吐大量批次前段校正 |
| **`feature_homography_roi`**（AKAZE 特徵點） | 抗雜亂背景、旋轉與透視變形幾何精度最高（0.1 px） | 需參考模板且跨不同持卡人時特徵點匹配會大幅衰減、耗時中偏高（511 ms） | 固定背景／標準模板比對、或作為極端透視變形時的備援校正 |
| **`dbnet_anchor`**（全圖偵測 + 標籤錨點） | 不受卡片外框與背景顏色影響，對紅墨 `統一編號` 緊密框選極準（校驗通過率 91.7%） | 耗時高（1025 ms）、未校正旋轉時易受寬字距與斜拍干擾 | 雜亂背景、卡片邊緣被裁切或手指遮擋外框的手機實拍照片 |
| **`hybrid_rectify_anchor`**（外框校正 + 錨點微調） | 結合正向透視校正與標籤微調，CER 較純固定比例 ROI 穩定 | 仍依賴外框偵測，且額外增加標籤偵測耗時（744 ms） | 需同時給多套 OCR（含 Tesseract）統一輸入乾淨正向裁切圖的場景 |

### 2. 影像前處理策略（5 種）

| 策略 | 優點 | 缺點 | 適用場景 |
| :--- | :--- | :--- | :--- |
| **`denoise_sharpen`** | 有效抑制細密防偽底紋並強化繁中筆畫（Stage 2 綜合第 1，CER 最低） | 略增前處理運算（< 20 ms） | 預設首選前處理，適用全部深度學習與 Tesseract 引擎 |
| **`raw`** | 零運算開銷、不破壞自然紋理 | 面對低對比／高底紋時 CER 略高於 `denoise_sharpen` | 追求極速推論或影像本身已為高解析清晰掃描件 |
| **`field_chromatic`** | 依紅／黑墨分色，在壓力測試下 EM 最高（25.8%）且有利紅墨 `統一編號` | 僅限 ROI 模式，單通道灰階對部分中文欄 CER 略升 | 專門針對紅墨 `統一編號` 或嚴重泛黃／偏色底紋之單欄強化 |
| **`clahe_lab`** | 可拉回嚴重陰影或曝光不足區域 | 同步放大防偽浮雕底紋對比，反而干擾 OCR | 僅建議用於極度背光／暗部死黑之補救情境 |
| **`adaptive_binarize`** | 經典文件掃描方法、資料量最小 | 將台灣身分證防偽底紋與微縮字線轉為黑斑，嚴重破壞辨識（EM 僅 9.1%） | **不建議用於台灣身分證**（僅適用於純白底黑字掃描文件） |

### 3. 地端繁體中文 OCR 引擎（4 套）

| 引擎 | 優點 | 缺點 | 適用場景 |
| :--- | :--- | :--- | :--- |
| **`RapidOCR (ONNX)`** | 冷啟動極快（~0.6–0.7 s）、記憶體低（399 MB 全圖）、部署最單純無框架衝突、全圖校驗通過率 91.7% | PP-OCRv3 繁中權重在無框單行 ROI 模式易受邊緣雜訊干擾 | **單張快速驗證、低記憶體環境、以及搭配全圖偵測擷取 `統一編號`／日期** |
| **`PaddleOCR (2.9.1 CPU)`** | **熱推論最快（ROI 175 ms / 全圖 545 ms）**、全圖校驗通過率 91.7%、生態系完整 | 冷啟動較慢（5.3–6.5 s）、套件相依重（易與 OpenCV / NumPy 2 衝突）、全圖記憶體逾 1 GB | **長駐型／一次性大量批次處理**（載入一次模型後連續處理數百至數千張圖） |
| **`EasyOCR (ch_tra / zh_tra_g1)`** | **ROI 模式繁體中文辨識準確率最高（Clean 72.7% / Stress 56.1%，CER 24.8%）**，完整保留 `發證日期` 與繁體字 | 純 CPU 下極慢（ROI 3.0 s、全圖 10.7 s）、記憶體最高（0.9–2.1 GB）、冷啟動 7–8 s | **以繁體中文準確率為最高優先的離線批次作業（務必搭配 ROI 裁切跳過 CRAFT）** |
| **`Tesseract 5.5 (chi_tra)`** | 冷啟動最快（~0.3 s）、記憶體極低（159 MB）、透過 `tesserocr` 免裝外部 exe | 對台灣身分證防偽底紋抗干擾能力最弱（CER 64%）、易受二值化破壞 | 極度受限記憶體的輕量基線，或僅用於乾淨白底英數欄位 |

---

## 實務選型與未來大量批次處理建議

根據本機 2 核心純 CPU / 16 GB RAM 實測數據，針對不同需求建議以下組合：

1. **高準確率離線批次（推薦用於未來「每個欄位都很重要」的一次性大量圖檔）**：
   * 採 **「雙引擎混合架構」**：先以 `contour_roi`（24 ms）校正卡片並套用 `denoise_sharpen`，**中文語意欄位（姓名、出生年月日、發證日期、父、母、配偶、役別、出生地、住址）交由 `EasyOCR` ROI 單行辨識**（Clean 72.7% EM），**紅墨 `統一編號` 與交叉校驗交由 `RapidOCR`（`det+rec`）**（校驗通過率 91.7%）。以每張約 3.5 秒推算，500 張身分證可在約 30 分鐘內於本機 2 核心 CPU 全離線完成，並以台灣身分證 mod-10 檢查碼與跨欄一致性自動標記少數須人工複核的異常件。
2. **極速／低記憶體單張或大批量初篩**：
   * 採 **`RapidOCR`（冷啟動快、低記憶體）** 或 **`PaddleOCR`（熱推論 175–545 ms，適合長駐大量批次）** 搭配全圖偵測 + 空間錨點映射，可於單張 1 秒內完成推論並保有 91.7% 結構化欄位校驗通過率。
3. **後續精準度進一步提升方向（未納入本次 POC）**：
   * 在 `contour_roi` 外框校正失敗（淺色背景）時，自動回退至 `RapidOCR` 全圖偵測模式，即可將壓力測試定位涵蓋率拉升至 100%。
   * 成對處理正反面時，加入反面左下 Code 39 條碼解碼，可對正面 `統一編號` 提供接近 100% 的雙重交叉驗證。
