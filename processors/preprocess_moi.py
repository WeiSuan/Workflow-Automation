import os
import sys
import re
from pathlib import Path
import pandas as pd
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime

def parse_85(path: str) -> pd.DataFrame:
    # Per user instruction, 8.5 should use the same parsing logic as 8.1 for the
    # sheet '年月monthly(2018.02新修正格式update)'. Delegate to parse_81 which
    # already implements the required behavior.
    # parse_85 uses same logic as 8.1 but output columns must be prefixed for 使用執照
    df = parse_81(path)
    # normalize: if parse_81 already prefixed with '建造執照_', remove it so 8.5 uses only '使用執照_'
    pref = df.copy()
    newcols = []
    for c in pref.columns:
        if c == '日期':
            newcols.append(c)
        else:
            s = str(c)
            if s.startswith('建造執照_'):
                s = s[len('建造執照_'):]
            newcols.append('使用執照_' + s)
    pref.columns = newcols
    return pref
import os
import sys
import re
from pathlib import Path
import pandas as pd
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime

# preprocess_moi.py
# usage: python preprocess_moi.py /path/to/YYYYMMDD

TARGET_FILES = [
    '4.5-辦理建物所有權登記',
    '8.1-核發建築物建造執照按用途別分',
    '8.5-核發建築物使用執照按用途別分'
]

# mapping from Chinese month markers to month number
CHINESE_MONTH_MAP = {
    '一':1, '二':2, '三':3, '四':4, '五':5, '六':6, '七':7, '八':8, '九':9, '十':10, '十一':11, '十二':12
}

# helper: normalize whitespace and fullwidth spaces
def norm(s):
    if s is None:
        return ''
    return re.sub(r"\s+", " ", str(s)).strip()


def chinese_month_to_num(s):
    # expect strings like '一　月 Jan.' or '　一　月 Jan.' or '一月'
    s = norm(s)
    # extract the leading Chinese numerals
    m = re.search(r'([一二三四五六七八九十]{1,3})', s)
    if not m:
        return None
    key = m.group(1).replace(' ', '')
    # normalize 十一/十二 etc
    if key in CHINESE_MONTH_MAP:
        return CHINESE_MONTH_MAP[key]
    # handle cases like '十', '十一', '十二'
    if key == '十':
        return 10
    if key == '十一':
        return 11
    if key == '十二':
        return 12
    return None


def is_year_total_row(cell_text):
    # detect rows that are year totals like '一○五年 2016' or contain '年' and a 3-digit ROC year
    if cell_text is None:
        return False
    s = str(cell_text)
    if '年' in s and re.search(r'\d{3,4}', s):
        return True
    # sometimes total rows contain '年度' or '總計'
    if '年度' in s or '總計' in s or '合計' in s:
        return True
    return False


def parse_45(path: str) -> pd.DataFrame:
    """
    Parse '4.5-辦理建物所有權登記' xlsx.
    Steps:
    - read entire sheet into DataFrame without header
    - remove row 0 and row 4 (1-indexed rows in user description)
    - combine rows 1-3 into header names
    - from row 5 (0-based index) onward, keep rows that are month rows, skip year total rows
    - convert month labels to YYYY-MM; if year is in ROC (e.g., 105), convert to AD
    """
    # Implement a dedicated parser for the 4.5 sheet layout.
    # Observed layout (1-indexed rows):
    # 1: noise (drop)
    # 2-4: header rows to be combined
    # 5+: data rows (month rows and possible year-total rows)

    # prefer the named sheet first as requested
    raw = None
    # 1. 讀取資料
    raw = None
    try:
        raw = read_sheet_by_name(path, '年月Monthly')
    except Exception:
        try:
            raw = robust_read_sheet(path)
        except Exception:
            raw = None
    if raw is None or raw.shape[0] < 6:
        return parse_multiheader_table(path, header_rows=4)

    # 2. row1為不需要資訊可以刪除。
    # 3. row2～4為multiple columns
    header_rows = raw.iloc[1:4].fillna('').astype(str)
    # 依照用戶指定順序組合欄位
    custom_headers = [
        '日期',
        '所有權第一次登記_棟數',
        '所有權第一次登記_面積(平方公尺)',
        '移轉登記_合計_棟數',
        '移轉登記_合計_面積(平方公尺)',
        '移轉登記_買賣_棟數',
        '移轉登記_買賣_面積(平方公尺)',
        '移轉登記_拍賣_棟數',
        '移轉登記_拍賣_面積(平方公尺)',
        '移轉登記_繼承_棟數',
        '移轉登記_繼承_面積(平方公尺)',
        '移轉登記_贈與_棟數',
        '移轉登記_贈與_面積(平方公尺)',
        '移轉登記_其他_棟數',
        '移轉登記_其他_面積(平方公尺)'
    ]

    # 4. row5為不需要的資訊
    # 5. 資料從 row6 (index 5) 開始
    data = raw.iloc[5:].reset_index(drop=True).copy()
    # 若欄位數不足則補空
    if data.shape[1] < len(custom_headers):
        for i in range(len(custom_headers) - data.shape[1]):
            data[i + data.shape[1]] = ''
    data = data.iloc[:, :len(custom_headers)]
    data.columns = custom_headers

    # 日期處理
    def to_ad_year(ystr: str):
        try:
            y = int(re.search(r'(\d{3,4})', str(ystr)).group(1))
        except Exception:
            return None
        if y < 1900:
            return y + 1911
        return y

    current_year = None
    out_rows = []
    for _, r in data.iterrows():
        t = norm(r['日期'])
        if t == '':
            continue
        if is_year_total_row(t):
            y = to_ad_year(t)
            if y is not None:
                current_year = y
            continue
        mnum = chinese_month_to_num(t)
        if mnum is not None:
            if current_year is None:
                continue
            date_str = f"{current_year:04d}-{int(mnum):02d}"
            row_dict = {col: r.get(col, '') for col in custom_headers}
            row_dict['日期'] = date_str
            out_rows.append(row_dict)
            continue
        m2 = re.search(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)', t)
        if m2 is not None:
            if current_year is None:
                continue
            mapp = {'Jan':1,'Feb':2,'Mar':3,'Apr':4,'May':5,'Jun':6,'Jul':7,'Aug':8,'Sep':9,'Oct':10,'Nov':11,'Dec':12}
            mm = mapp.get(m2.group(1), None)
            if mm is None:
                continue
            date_str = f"{current_year:04d}-{mm:02d}"
            row_dict = {col: r.get(col, '') for col in custom_headers}
            row_dict['日期'] = date_str
            out_rows.append(row_dict)
            continue
        m3 = re.match(r'(\d{4})[\-/](\d{1,2})', t)
        if m3:
            y = int(m3.group(1)); mm = int(m3.group(2))
            date_str = f"{y:04d}-{mm:02d}"
            row_dict = {col: r.get(col, '') for col in custom_headers}
            row_dict['日期'] = date_str
            out_rows.append(row_dict)
            continue
        continue

    if not out_rows:
        return pd.DataFrame(columns=custom_headers)

    out_df = pd.DataFrame(out_rows)
    # 數值欄位轉型
    for col in out_df.columns:
        if col == '日期':
            continue
        cleaned = out_df[col].astype(str).str.replace(r"[^0-9\-]", "", regex=True)
        cleaned = cleaned.replace({'': pd.NA})
        out_df[col] = pd.to_numeric(cleaned, errors='coerce').astype('Int64')
    return out_df


def parse_multiheader_table(path: str, header_rows: int = 4) -> pd.DataFrame:
    """Generic parser for tables with multiple header rows (e.g., 8.1 / 8.5).
    - Reads sheet (sheet 0) via robust_read_sheet
    - Combines first `header_rows` rows to make column headers
    - Scans subsequent rows for year-total rows and month rows (uses same helpers as parse_45)
    - Produces a tidy DataFrame with `日期` and cleaned numeric columns (Int64)
    """
    raw = robust_read_sheet(path)
    if raw.shape[0] < header_rows + 1:
        # fallback: return raw
        return raw

    # build headers from first header_rows rows
    hr = raw.iloc[:header_rows].fillna('').astype(str)
    headers = []
    for col in hr.columns:
        parts = [norm(x) for x in hr[col].tolist() if norm(x) != '']
        hdr = ' '.join(parts) if parts else f'col{col}'
        headers.append(hdr)
    # make unique
    def make_unique_local(lst):
        seen = {}
        out = []
        for x in lst:
            if x in seen:
                seen[x] += 1
                out.append(f"{x}_{seen[x]}")
            else:
                seen[x] = 0
                out.append(x)
        return out
    headers = make_unique_local(headers)

    data = raw.iloc[header_rows:].copy()
    data.columns = headers

    first_col = headers[0]
    out_rows = []
    current_year = None
    for _, r in data.iterrows():
        cell0 = r[first_col]
        if pd.isna(cell0):
            continue
        t = str(cell0).strip()
        if t == '':
            continue
        if is_year_total_row(t):
            m = re.search(r'(\d{3,4})', t)
            if m:
                y = int(m.group(1))
                if y < 1900:
                    y = y + 1911
                current_year = y
            continue
        mnum = chinese_month_to_num(t)
        if mnum is None:
            m2 = re.search(r'([JFMASOND][a-z]{2})', t)
            if m2:
                mapp = {'Jan':1,'Feb':2,'Mar':3,'Apr':4,'May':5,'Jun':6,'Jul':7,'Aug':8,'Sep':9,'Oct':10,'Nov':11,'Dec':12}
                key = m2.group(1)[:3]
                mnum = mapp.get(key, None)
        if mnum is None:
            # sometimes the row starts with yyyy-mm already
            m3 = re.match(r'(\d{4})[\-/](\d{1,2})', t)
            if m3:
                y = int(m3.group(1)); mm = int(m3.group(2))
                date_str = f"{y:04d}-{mm:02d}"
                row = r.copy()
                row[first_col] = date_str
                out_rows.append(row)
                continue
            # otherwise skip
            continue
        if current_year is None:
            mfn = re.search(r'_(\d{6,8})', os.path.basename(path))
            if mfn:
                ymd = mfn.group(1)
                year = int(ymd[:4])
            else:
                year = 1900
        else:
            year = current_year
        mm = int(mnum)
        date_str = f"{year:04d}-{mm:02d}"
        row = r.copy()
        row[first_col] = date_str
        out_rows.append(row)

    if not out_rows:
        # fallback: return data with generated headers
        data.columns = headers
        return data

    out_df = pd.DataFrame(out_rows)
    out_df.columns = headers
    # drop empty cols
    tmp = out_df.replace({None: ''}).astype(str).apply(lambda col: col.str.strip())
    non_empty = [c for c in tmp.columns if not (tmp[c] == '').all()]
    out_df = out_df[non_empty].copy()
    # rename first col to 日期
    if len(out_df.columns) > 0:
        first = out_df.columns[0]
        out_df = out_df.rename(columns={first: '日期'})
    # normalize names
    newcols = [re.sub(r"\s+", " ", str(c)).strip() for c in out_df.columns]
    out_df.columns = newcols

    # clean numeric columns
    tidy = out_df.copy()
    # strip strings
    tidy = tidy.fillna('').astype(str).apply(lambda col: col.str.strip())
    for col in tidy.columns:
        if col == '日期':
            continue
        cleaned = tidy[col].astype(str).str.replace(r"[^0-9\-]", "", regex=True)
        cleaned = cleaned.replace('', pd.NA)
        tidy[col] = pd.to_numeric(cleaned, errors='coerce').astype('Int64')

    return tidy


def parse_81(path: str) -> pd.DataFrame:
    """Parse 8.1 file using the sheet name requested by user.
    Rules: drop first row, combine next 4 rows into headers, then extract month rows from the remainder.
    """
    # try to read the named sheet first (user requested specific sheet name)
    raw = None
    try:
        raw = read_sheet_by_name(path, '年月monthly(2018.02新修正格式update)')
    except Exception:
        try:
            raw = robust_read_sheet(path)
        except Exception:
            raw = None

    if raw is None:
        raise RuntimeError('cannot read file for 8.1: ' + str(path))

    if raw.shape[0] < 6:
        # fallback to generic parser
        return parse_multiheader_table(path, header_rows=4)

    # drop the very first row (noise)
    raw2 = raw.iloc[1:].reset_index(drop=True)

    # build headers from rows 0..3
    hr = raw2.iloc[0:4].fillna('').astype(str)
    headers = []
    for col in hr.columns:
        parts = [norm(x) for x in hr[col].tolist() if norm(x) != '']
        hdr = ' '.join(parts) if parts else f'col{col}'
        headers.append(hdr)

    # make unique
    seen = {}
    newh = []
    for x in headers:
        if x in seen:
            seen[x] += 1
            newh.append(f"{x}_{seen[x]}")
        else:
            seen[x] = 0
            newh.append(x)
    headers = newh

    data = raw2.iloc[4:].copy()
    data.columns = headers

    # extract month rows similar to parse_multiheader_table
    first_col = headers[0]
    out_rows = []
    current_year = None
    for _, r in data.iterrows():
        cell0 = r[first_col]
        if pd.isna(cell0):
            continue
        t = str(cell0).strip()
        if t == '':
            continue
        if is_year_total_row(t):
            m = re.search(r'(\d{3,4})', t)
            if m:
                y = int(m.group(1))
                if y < 1900:
                    y = y + 1911
                current_year = y
            continue
        mnum = chinese_month_to_num(t)
        if mnum is None:
            m2 = re.search(r'([JFMASOND][a-z]{2})', t)
            if m2:
                mapp = {'Jan':1,'Feb':2,'Mar':3,'Apr':4,'May':5,'Jun':6,'Jul':7,'Aug':8,'Sep':9,'Oct':10,'Nov':11,'Dec':12}
                key = m2.group(1)[:3]
                mnum = mapp.get(key, None)
        if mnum is None:
            # sometimes yyyy-mm present
            m3 = re.match(r'(\d{4})[\-/](\d{1,2})', t)
            if m3:
                y = int(m3.group(1)); mm = int(m3.group(2))
                date_str = f"{y:04d}-{mm:02d}"
                row = r.copy()
                row[first_col] = date_str
                out_rows.append(row)
            continue
        if current_year is None:
            mfn = re.search(r'_(\d{6,8})', os.path.basename(path))
            if mfn:
                ymd = mfn.group(1)
                year = int(ymd[:4])
            else:
                year = 1900
        else:
            year = current_year
        mm = int(mnum)
        date_str = f"{year:04d}-{mm:02d}"
        row = r.copy()
        row[first_col] = date_str
        out_rows.append(row)

    if not out_rows:
        # fallback to generic
        return parse_multiheader_table(path, header_rows=4)

    df = pd.DataFrame(out_rows)
    df.columns = headers
    tmp = df.replace({None: ''}).astype(str).apply(lambda col: col.str.strip())
    non_empty = [c for c in tmp.columns if not (tmp[c] == '').all()]
    df = df[non_empty].copy()
    if len(df.columns) > 0:
        first = df.columns[0]
        df = df.rename(columns={first: '日期'})
    df.columns = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]

    # mapping per user: build tidy with special residential naming
    cols = df.columns.tolist()
    used = set()
    def find_col_local(keywords):
        for c in cols:
            if c in used:
                continue
            s = str(c)
            for k in keywords:
                if k in s:
                    used.add(c)
                    return c
        return None

    tidy = {'日期': df['日期'].astype(str).tolist()}
    mappings81 = [
        ('總計_件數', ['件數', 'Cases', 'Total Cases']),
        ('總計_總樓地板面積', ['總樓地板面積', 'Total Floor Area']),
        ('住宅類_住宅_宅數', ['宅數', 'Houses', '住宅']),
        ('住宅類_住宅_總樓地板面積', ['住宅', '總樓地板面積', 'H-2']),
        ('住宅類_宿舍安養_總樓地板面積', ['宿舍', '安養', 'Dormitory', 'Care']),
        ('商業類_總樓地板面積', ['商業', 'Commerce', 'B類']),
        ('工業倉儲類_總樓地板面積', ['工業', '倉儲', 'Industry', 'Storage', 'C類']),
        ('辦公服務類_總樓地板面積', ['辦公', '服務', 'Business', 'Service', 'G類']),
        ('休閒文教類_總樓地板面積', ['休閒', '文教', 'Leisure', 'Education', 'D類']),
        ('衛生福利類_總樓地板面積', ['衛生', '福利', '更生', 'Health', 'Welfare', 'F類']),
        ('其他_公共集會_總樓地板面積', ['公共集會', 'Assembly', 'A類']),
        ('其他_宗教殯葬_總樓地板面積', ['宗教', '殯葬', 'Religion', 'Funeral', 'E類']),
        ('其他_危險物品_總樓地板面積', ['危險', 'Hazard', 'I類']),
        ('其他_其他_總樓地板面積', ['其他類', 'Others']),
        ('其他_農業設施_總樓地板面積', ['農業', 'Agricultural', 'facility'])
    ]

    for tgt, keys in mappings81:
        col = find_col_local(keys)
        if col and col in df.columns:
            tidy[tgt] = df[col].tolist()
        else:
            tidy[tgt] = [''] * len(df)

    tidy_df = pd.DataFrame(tidy)
    for col in tidy_df.columns:
        if col == '日期':
            continue
        cleaned = pd.Series(tidy_df[col]).astype(str).str.replace(r"[^0-9\-]", "", regex=True)
        cleaned = cleaned.replace({'': pd.NA})
        tidy_df[col] = pd.to_numeric(cleaned, errors='coerce').astype('Int64')

    # add prefix for 8.1 output columns (except 日期)
    prefixed = tidy_df.copy()
    newcols = []
    for c in prefixed.columns:
        if c == '日期':
            newcols.append(c)
        else:
            newcols.append('建造執照_' + str(c))
    prefixed.columns = newcols
    return prefixed


def read_sheet_by_name(path: str, sheet_name: str) -> pd.DataFrame:
    """Parse an xlsx package and return a DataFrame for the named sheet (header=None).
    Uses ElementTree to correctly handle sharedStrings rich text and namespaces.
    """
    ns = {'main': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
          'rel': 'http://schemas.openxmlformats.org/package/2006/relationships'}
    with zipfile.ZipFile(path) as z:
        namelist = z.namelist()
        # parse sharedStrings
        ss = []
        if 'xl/sharedStrings.xml' in namelist:
            root = ET.fromstring(z.read('xl/sharedStrings.xml'))
            for si in root.findall('main:si', ns):
                texts = []
                # collect all <t> under this si
                for t in si.findall('.//main:t', ns):
                    texts.append(t.text if t.text is not None else '')
                ss.append(''.join(texts))
        # parse workbook and rels to map sheet name -> target
        wb = ET.fromstring(z.read('xl/workbook.xml'))
        sheets = wb.find('main:sheets', ns)
        target = None
        for s in sheets.findall('main:sheet', ns):
            name = s.get('name')
            if name == sheet_name:
                rid = s.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
                for r in rels.findall('rel:Relationship', ns):
                    if r.get('Id') == rid:
                        target = r.get('Target')
                        break
                break
        if target is None:
            raise RuntimeError(f"sheet {sheet_name} not found")
        sheet_path = 'xl/' + target
        sheet_root = ET.fromstring(z.read(sheet_path))
        rows = sheet_root.findall('.//main:sheetData/main:row', ns)
        parsed = []
        maxcol = 0
        for row in rows:
            rowcells = {}
            for c in row.findall('main:c', ns):
                ref = c.get('r')
                # column letters
                m = re.match(r'([A-Za-z]+)(\d+)', ref)
                if not m:
                    continue
                colletters = m.group(1)
                # convert letters to index
                idx = 0
                for ch in colletters:
                    idx = idx*26 + (ord(ch.upper())-64)
                if idx > maxcol:
                    maxcol = idx
                t = c.get('t')
                v = c.find('main:v', ns)
                if v is not None:
                    if t == 's':
                        val = ss[int(v.text)] if int(v.text) < len(ss) else v.text
                    else:
                        val = v.text
                else:
                    is_elem = c.find('main:is', ns)
                    if is_elem is not None:
                        texts = [t.text if t.text is not None else '' for t in is_elem.findall('.//main:t', ns)]
                        val = ''.join(texts)
                    else:
                        val = ''
                rowcells[idx-1] = val
            parsed.append([rowcells.get(i, '') for i in range(maxcol)])
        # normalize lengths
        maxlen = max((len(r) for r in parsed), default=0)
        parsed = [r + ['']*(maxlen-len(r)) for r in parsed]
        import pandas as pd
        return pd.DataFrame(parsed)


def xlsx_zip_parse(path: str) -> pd.DataFrame:
    import zipfile, re
    z = zipfile.ZipFile(path)
    ss = {}
    if 'xl/sharedStrings.xml' in z.namelist():
        s = z.read('xl/sharedStrings.xml').decode('utf-8')
        texts = re.findall(r'<t[^>]*>(.*?)</t>', s, flags=re.S)
        for i, t in enumerate(texts):
            ss[i] = t
    sheet = None
    for n in z.namelist():
        if n.startswith('xl/worksheets/sheet') and n.endswith('.xml'):
            sheet = z.read(n).decode('utf-8')
            break
    if sheet is None:
        raise RuntimeError('no sheet xml')
    rows = []
    row_matches = re.findall(r'<row[^>]*>(.*?)</row>', sheet, flags=re.S)
    for rm in row_matches:
        cells = re.findall(r'<c[^>]*>(.*?)</c>', rm, flags=re.S)
        vals = []
        for c in cells:
            v = re.search(r'<v>(.*?)</v>', c, flags=re.S)
            if v:
                txt = v.group(1)
                try:
                    idx = int(txt)
                    vals.append(ss.get(idx, txt))
                except Exception:
                    vals.append(txt)
            else:
                vals.append('')
        rows.append(vals)
    return pd.DataFrame(rows)


def robust_read_sheet(path: str) -> pd.DataFrame:
    # try openpyxl first, then pandas, then zip/xml
    try:
        return pd.read_excel(path, sheet_name=0)
    except Exception:
        try:
            return pd.read_excel(path, sheet_name=0, engine='openpyxl')
        except Exception:
            # try zip/xml for xlsx
            try:
                return xlsx_zip_parse(path)
            except Exception:
                raise

def process_folder(folder: str, overwrite: bool = False):

    original_folder = os.path.join(folder, "original") 
    result_folder = os.path.join(folder, "result")
    
    files = os.listdir(original_folder)
    results = {}
    for pref in TARGET_FILES:
        candidates = [f for f in files if f.startswith(pref) and f.lower().endswith(('.xls', '.xlsx'))]
        if not candidates:
            print('no file for', pref)
            results[pref] = None
            continue
        # prefer original files (exclude already-processed '(修正)')
        origs = [c for c in candidates if '(修正)' not in c]
        if origs:
            f = sorted(origs)[0]
        else:
            f = sorted(candidates)[0]
        src = os.path.join(original_folder, f)
        # normalize base: if file already has '(修正)' remove it before appending
        base = os.path.splitext(f)[0]
        if base.endswith('(修正)'):
            base = base[: -len('(修正)')]
        out_name = f"{base}(修正).xlsx"
        out_path = os.path.join(result_folder, out_name)
        try:
            if pref.startswith('4.5'):
                df = parse_45(src)
            elif pref.startswith('8.1'):
                df = parse_81(src)
            else:
                df = parse_85(src)
            # if file exists and overwrite is False, skip
            if os.path.exists(out_path) and not overwrite:
                print('skipping (exists):', out_path)
                results[str(src)] = str(out_path)
            else:
                df.to_excel(out_path, index=False)
                print('wrote', out_path)
                try:
                    print(f'OUTPUT: {out_path}')
                except Exception:
                    print('OUTPUT: ' + str(out_path))
                results[str(src)] = str(out_path)
        except Exception as e:
            print('failed processing', src, e)
            results[str(src)] = None
    return results

def main(date_tag: str = None):
    data_folder = os.path.join(".", "data", date_tag)
    process_folder(data_folder, overwrite=True)

if __name__ == '__main__':
    date_tag = datetime.now().strftime('%Y%m%d')
    main(date_tag)
