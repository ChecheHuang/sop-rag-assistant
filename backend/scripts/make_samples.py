"""產生 samples/ 底下的虛構範例 SOP（PDF、Word、Excel）。

公司、人名、機台編號、料號、表單代碼全部是虛構的。
用法：cd backend && uv run python scripts/make_samples.py
PDF 嵌入 Noto Sans TC（SIL OFL 授權）；字型路徑可用環境變數 SAMPLE_FONT 覆寫。
"""

import os
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "samples"
FONT_PATH = os.environ.get("SAMPLE_FONT", "C:/Windows/Fonts/NotoSansTC-VF.ttf")
FONT_NAME = "NotoSansTC"
DISCLAIMER = "本文件為虛構範例，公司名稱「青禾精密」與所有編號皆為虛構。"

# ---------- 設備保養 SOP（PDF，三頁，每頁一個主題，用來驗證頁碼） ----------

MAINTENANCE_PAGES = [
    (
        "設備保養標準作業程序（SOP-ME-002）",
        [
            DISCLAIMER,
            "1. 目的：確保生產設備維持正常運作，降低非計畫停機時間，並使保養紀錄可追溯。",
            "2. 適用範圍：本程序適用於青禾精密一廠所有 CNC 加工機、射出成型機與沖床。",
            "3. 權責：設備課負責每月與每季保養；各生產線操作員負責每日點檢；"
            "設備課長負責審核保養紀錄。",
            "4. 機台清單：",
            "CNC-A01、CNC-A02：五軸 CNC 加工機，位於 A 區，主要加工鋁合金外殼。",
            "INJ-B05：180 噸射出成型機，位於 B 區，生產 PC 與 ABS 塑膠件。",
            "PRS-C12：80 噸沖床，位於 C 區，沖壓不鏽鋼支架。",
        ],
    ),
    (
        "5. 保養項目與週期",
        [
            "5.1 每日點檢（操作員）：開機前確認油壓表在 4.5 至 5.5 MPa 之間，"
            "檢查防護門連鎖開關是否正常，清除切屑與油污。",
            "5.2 CNC-A01、CNC-A02 每週保養：檢查主軸潤滑油位，低於刻度下限時補充 ISO VG32 潤滑油；"
            "清潔冷卻液過濾網；確認刀庫換刀動作順暢。",
            "5.3 INJ-B05 每月保養：清潔料管與螺桿，檢查加熱圈電阻值，"
            "模溫機水路每月以除垢劑循環 30 分鐘。",
            "5.4 PRS-C12 每月保養：檢查離合器與煞車間隙，標準為 0.3 至 0.5 mm；"
            "滑塊導軌加注黃油；確認雙手操作按鈕與光柵安全裝置有效。",
            "5.5 每季保養（設備課）：全部機台更換液壓油濾心，校正 CNC 機台的定位精度，"
            "定位誤差超過 0.01 mm 須調整後重新量測。",
        ],
    ),
    (
        "6. 異常處理與紀錄",
        [
            "6.1 點檢或保養時發現異常，操作員應立即停機、掛上「設備異常停用」紅牌，"
            "並撥打維修專線分機 1399 通知設備課。",
            "6.2 設備課應於 2 小時內到場判定；無法於當班修復者，"
            "由生產管理課調整排程並通知相關客戶業務。",
            "6.3 所有保養與維修結果須填寫「設備保養紀錄表（MF-07）」，"
            "異常維修另填「設備維修單（MF-11）」，並註明更換零件料號與工時。",
            "6.4 MF-07 與 MF-11 由設備課保存三年，供內部稽核與客戶稽核查閱。",
            "7. 相關文件：不良品處理流程（QP-005）、量具校正管理辦法（QP-008）。",
        ],
    ),
]

# ---------- 不良品處理流程（Word，用標題層級驗證章節路徑） ----------

DEFECT_DOC = [
    ("title", "不良品處理流程（QP-005）"),
    ("p", DISCLAIMER),
    ("h1", "1 目的"),
    ("p", "規範生產過程中發現不良品時的標示、隔離、判定與處置方式，避免不良品流入下一製程或出貨。"),
    ("h1", "2 適用範圍"),
    ("p", "適用於進料檢驗、製程檢驗、最終檢驗及客戶退貨所發現的所有不良品。"),
    ("h1", "3 名詞定義"),
    ("p", "MRB（Material Review Board）：由品保、生產、工程三方組成的不良品判定小組。"),
    ("p", "特採：不良品經評估不影響功能與安全，在客戶同意下允收使用。"),
    ("h1", "4 處理流程"),
    ("h2", "4.1 發現與標示"),
    (
        "p",
        "發現不良品的人員應立即貼上紅色「不良品標籤（QF-12）」，註明料號、數量、不良現象與發現站別。",
    ),
    ("h2", "4.2 隔離"),
    ("p", "不良品須在 1 小時內移至紅色隔離區，隔離區上鎖，鑰匙由品保課保管。"),
    ("p", "同批次的半成品與成品一併暫停流動，等待 MRB 判定。"),
    ("h2", "4.3 判定"),
    (
        "p",
        "品保課於 24 小時內召開 MRB 會議，填寫「MRB 判定單（QF-15）」，"
        "判定結果分為重工、特採、報廢三種。",
    ),
    ("h2", "4.4 處置"),
    ("h3", "4.4.1 重工"),
    ("p", "由生產課依工程課提供的重工指示執行，重工後須經品保課 100% 全檢合格才可放行。"),
    ("h3", "4.4.2 特採"),
    ("p", "業務課取得客戶書面同意後，品保課在 QF-15 註記特採編號，出貨標籤加註「特採」字樣。"),
    ("h3", "4.4.3 報廢"),
    (
        "p",
        "填寫「報廢申請單（QF-21）」，金額超過新台幣 5 萬元須經廠長核准，報廢品由廠務課統一處理。",
    ),
    ("h1", "5 相關表單"),
    (
        "table",
        [
            ["表單代碼", "名稱", "保存單位", "保存年限"],
            ["QF-12", "不良品標籤", "品保課", "1 年"],
            ["QF-15", "MRB 判定單", "品保課", "3 年"],
            ["QF-21", "報廢申請單", "廠務課", "3 年"],
        ],
    ),
]

# ---------- 料號與檢驗標準對照表（Excel，用來測關鍵字搜尋） ----------

PART_HEADER = ["料號", "品名", "材質", "檢驗項目", "允收標準", "抽樣方式", "檢驗頻率"]
PART_ROWS = [
    [
        "PN-1001-A",
        "鋁合金外殼（上蓋）",
        "AL6061",
        "外觀",
        "無刮傷、無壓痕，色差 ΔE ≤ 1.5",
        "AQL 0.65",
        "每批",
    ],
    ["PN-1001-B", "鋁合金外殼（下蓋）", "AL6061", "尺寸", "長 182.0 ± 0.05 mm", "AQL 0.65", "每批"],
    ["PN-1002-A", "散熱鰭片", "AL1050", "平面度", "≤ 0.1 mm", "每批 5 pcs", "每批"],
    ["PN-1003-A", "陽極處理側板", "AL5052", "膜厚", "10 ~ 15 μm", "每批 3 pcs", "每批"],
    ["PN-2001-A", "PC 透明視窗", "PC", "透光率", "≥ 88%", "每批 5 pcs", "每批"],
    ["PN-2002-A", "ABS 按鍵", "ABS", "外觀", "無縮水、無毛邊", "AQL 1.0", "每批"],
    ["PN-2002-B", "ABS 按鍵（黑）", "ABS", "色差", "ΔE ≤ 1.0", "AQL 1.0", "每批"],
    [
        "PN-2003-A",
        "PC+ABS 底座",
        "PC+ABS",
        "落球衝擊",
        "500 g 鋼球 50 cm 落下無破裂",
        "每批 2 pcs",
        "每週",
    ],
    ["PN-2004-A", "TPE 防滑墊", "TPE", "硬度", "Shore A 60 ± 5", "每批 3 pcs", "每批"],
    ["PN-3001-A", "不鏽鋼支架", "SUS304", "尺寸", "孔距 45.0 ± 0.1 mm", "AQL 0.65", "每批"],
    ["PN-3001-B", "不鏽鋼支架（加長）", "SUS304", "尺寸", "孔距 60.0 ± 0.1 mm", "AQL 0.65", "每批"],
    ["PN-3002-A", "彈片", "SUS301", "彈力", "1.2 ~ 1.6 N", "每批 10 pcs", "每批"],
    ["PN-3003-A", "接地片", "C5191 磷青銅", "電阻", "≤ 20 mΩ", "每批 5 pcs", "每批"],
    ["PN-3021-A", "鉸鏈組", "SUS304+POM", "開合壽命", "20,000 次無鬆脫", "每批 1 pcs", "每月"],
    ["PN-4001-A", "M3 x 6 螺絲", "碳鋼鍍鎳", "扭力", "破壞扭力 ≥ 1.8 N·m", "每批 13 pcs", "每批"],
    ["PN-4002-A", "M2 x 4 螺絲", "不鏽鋼", "鹽霧測試", "48 小時無紅鏽", "每批 5 pcs", "每季"],
    ["PN-5001-A", "主機板固定架", "SPCC 鍍鋅", "鍍層附著", "百格測試 ≥ 4B", "每批 3 pcs", "每批"],
    ["PN-5002-A", "電源線材組", "PVC", "耐電壓", "AC 1500 V 1 分鐘無崩潰", "全檢", "每批"],
    ["PN-5003-A", "排線", "PVC", "導通", "全部線路導通", "全檢", "每批"],
    ["PN-6001-A", "包裝彩盒", "300 g 銅版紙", "印刷", "色差 ΔE ≤ 3，無錯字", "AQL 2.5", "每批"],
    ["PN-6002-A", "緩衝內襯", "EPE", "尺寸", "± 1 mm", "AQL 2.5", "每批"],
    ["PN-6003-A", "外箱", "AB 楞紙箱", "抗壓", "≥ 250 kgf", "每批 1 pcs", "每月"],
]

GAUGE_HEADER = ["量具編號", "名稱", "量測範圍", "校正週期", "保管單位"]
GAUGE_ROWS = [
    ["GA-001", "數位卡尺", "0 ~ 150 mm", "6 個月", "品保課"],
    ["GA-002", "數位卡尺", "0 ~ 300 mm", "6 個月", "品保課"],
    ["GA-010", "外徑分厘卡", "0 ~ 25 mm", "12 個月", "品保課"],
    ["GA-021", "膜厚計", "0 ~ 1500 μm", "12 個月", "品保課"],
    ["GA-030", "色差計", "L*a*b*", "12 個月", "品保課"],
    ["GA-041", "扭力計", "0.2 ~ 5 N·m", "6 個月", "生產課"],
    ["GA-050", "三次元量床", "800 x 600 x 500 mm", "12 個月", "品保課"],
    ["GA-061", "耐壓測試器", "AC 0 ~ 5 kV", "12 個月", "品保課"],
]


def build_pdf(path: Path) -> None:
    pdfmetrics.registerFont(TTFont(FONT_NAME, FONT_PATH))
    title = ParagraphStyle("title", fontName=FONT_NAME, fontSize=16, leading=24, spaceAfter=12)
    body = ParagraphStyle(
        "body", fontName=FONT_NAME, fontSize=11, leading=18, spaceAfter=8, wordWrap="CJK"
    )
    story = [
        flowable
        for page_number, (heading, paragraphs) in enumerate(MAINTENANCE_PAGES)
        for flowable in [
            *([PageBreak()] if page_number else []),
            Paragraph(heading, title),
            Spacer(1, 0.3 * cm),
            *[Paragraph(text, body) for text in paragraphs],
        ]
    ]
    SimpleDocTemplate(str(path), pagesize=A4, title="設備保養標準作業程序").build(story)


def build_docx(path: Path) -> None:
    document = Document()
    heading_levels = {"h1": 1, "h2": 2, "h3": 3}
    for kind, content in DEFECT_DOC:
        if kind == "title":
            document.add_heading(content, level=0)
        elif kind in heading_levels:
            document.add_heading(content, level=heading_levels[kind])
        elif kind == "table":
            table = document.add_table(rows=len(content), cols=len(content[0]))
            table.style = "Table Grid"
            for row, values in zip(table.rows, content, strict=True):
                for cell, value in zip(row.cells, values, strict=True):
                    cell.text = value
        else:
            document.add_paragraph(content)
    document.save(path)


def build_xlsx(path: Path) -> None:
    workbook = Workbook()
    sheets = [("料號檢驗標準", PART_HEADER, PART_ROWS), ("量具清單", GAUGE_HEADER, GAUGE_ROWS)]
    for index, (title, header, rows) in enumerate(sheets):
        sheet = workbook.active if index == 0 else workbook.create_sheet()
        sheet.title = title
        sheet.append(header)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in rows:
            sheet.append(row)
    workbook.save(path)


def main() -> None:
    SAMPLES_DIR.mkdir(exist_ok=True)
    outputs = {
        "設備保養SOP.pdf": build_pdf,
        "不良品處理流程.docx": build_docx,
        "料號與檢驗標準對照表.xlsx": build_xlsx,
    }
    for filename, build in outputs.items():
        build(SAMPLES_DIR / filename)
        print(SAMPLES_DIR / filename)


if __name__ == "__main__":
    main()
