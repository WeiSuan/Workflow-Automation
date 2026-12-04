import os
import pandas as pd
from datetime import datetime, timedelta

def get_latest_result_folder(base_dir='./data'):
    folders = [f for f in os.listdir(base_dir) if f.isdigit() and len(f) == 8]
    if not folders:
        raise FileNotFoundError('No date folders found in ./data')
    latest = sorted(folders)[-1]
    return os.path.join(base_dir, latest, 'result')

def read_all_excels(result_dir):
    dfs = {}
    for fn in os.listdir(result_dir):
        if fn.endswith('.xlsx'):
            path = os.path.join(result_dir, fn)
            try:
                df = pd.read_excel(path)
                dfs[fn] = df
            except Exception as e:
                print(f'Failed to read {fn}: {e}')
    return dfs

def preprocess_df(name, df):
    if '日期' not in df.columns:
        return None
    if '員工工時_行業別' in df.columns:
        df = df[df['員工工時_行業別'] == '工業及服務業'].copy()
    if '縣市別' in df.columns:
        df = df[df['縣市別'].astype(str).str.strip() == '合計'].copy()
    df = df.drop_duplicates(subset=['日期'])
    df = df.set_index('日期')
    return df

def build_long_table(dfs):
    processed = []
    for name, df in dfs.items():
        pdf = preprocess_df(name, df)
        if pdf is not None:
            processed.append(pdf)
    if not processed:
        return pd.DataFrame()
    merged = pd.concat(processed, axis=1, join='outer')
    merged = merged[~merged.index.duplicated(keep='first')]
    # 只顯示 2025-10 之後
    merged = merged[merged.index >= '2025-10']
    long_rows = []
    for col in merged.columns:
        src = None
        for fname in dfs:
            if col in dfs[fname].columns:
                src = fname.split('_')[0]
                break
        name = col
        for prefix in ['員工工時_', '減少工時_', '失業率_', '外銷訂單_', '機械出口值']:
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        for dt, val in merged[col].items():
            if pd.isna(val):
                continue
            long_rows.append({
                '日期': dt,
                '資料來源': src or '',
                '資料名稱': col,
                '數值': val
            })
    return pd.DataFrame(long_rows)


def normalize_key(value):
    if pd.isna(value):
        return ''
    return ' '.join(str(value).replace('\n', ' ').split())


def find_update_template(base_dir='./data', current_date=None):
    candidates = []
    for folder in os.listdir(base_dir):
        if not folder.isdigit() or len(folder) != 8 or (current_date and folder >= current_date):
            continue
        path = os.path.join(base_dir, folder, f'總經資料更新_{folder}.xlsx')
        if os.path.exists(path):
            candidates.append((folder, path))
    if not candidates:
        raise FileNotFoundError('No previous 總經資料更新 workbook found')
    return sorted(candidates)[-1][1]


def update_macro_workbook(template_path, long_df, mapping, output_path):
    template = pd.read_excel(template_path, dtype=object)
    if len(template.columns) < 4:
        raise ValueError('總經資料更新 workbook has no monthly columns')
    template.columns = [
        f'{int(column):04d}' if str(column).strip().isdigit() and len(str(column).strip()) == 4 else column
        for column in template.columns
    ]

    # Preserve the template's full history and identify only the latest four source months.
    date_values = pd.to_datetime(long_df['日期'], errors='coerce').dropna()
    if date_values.empty:
        raise ValueError('No valid dates in aggregated macro data')
    latest_month = date_values.max().to_period('M')
    update_months = [latest_month - offset for offset in range(3, -1, -1)]
    update_columns = [f'{month.year % 100:02d}{month.month:02d}' for month in update_months]

    value_lookup = {}
    for _, item in long_df.iterrows():
        item_date = pd.to_datetime(item['日期'], errors='coerce')
        if pd.isna(item_date):
            continue
        month = item_date.to_period('M')
        if month not in update_months or pd.isna(item['數值']) or str(item['數值']).strip() == '':
            continue
        key = (
            normalize_key(item['資料來源']),
            normalize_key(item['資料名稱']),
            month,
        )
        value_lookup[key] = item['數值']

    mapping_lookup = {
        (normalize_key(row['資料來源']), normalize_key(row['資料名稱'])): row
        for _, row in mapping.iterrows()
    }
    current_indicator = ''
    for row_index, template_row in template.iterrows():
        row_indicator = normalize_key(template_row.iloc[1])
        if row_indicator not in {'', '指標項目'}:
            current_indicator = row_indicator
        indicator = current_indicator
        indicator_type = normalize_key(template_row.iloc[2])
        if indicator in {'', '指標項目'}:
            continue

        match = None
        for mapping_row in mapping_lookup.values():
            if normalize_key(mapping_row['指標項目']) == indicator and normalize_key(mapping_row['指標類型']) == indicator_type:
                match = mapping_row
                break
        if match is None:
            continue

        source = normalize_key(match['資料來源'])
        name = normalize_key(match['資料名稱'])
        for month, column in zip(update_months, update_columns):
            value = value_lookup.get((source, name, month))
            if value is not None:
                if column not in template.columns:
                    template[column] = pd.NA
                template.at[row_index, column] = value

    template.to_excel(output_path, index=False)
    return update_columns

def main():
    # 直接在程式中定義指標對照表
    mapping_data = [
        ['SCC','延噸公里(百萬噸公里)','','汽車客貨運量概況','汽車貨運延噸公里(百萬噸公里)'],
        ['SCC','聯結車高速公路通行輛次(萬輛)','','高速公路計程收費通行量','聯結車_高速公路通行量(萬輛)'],
        ['SCC','加油站柴油銷售量','','各縣市加油站汽柴油銷售分析表','柴 油'],
        ['SCC','國際商港貨櫃實櫃裝卸量(個數)','','國際商港貨櫃裝卸量','實櫃_港口別總計_貨櫃類型別總計'],
        ['SCC','汽車貨運噸數(百萬公噸)','','汽車客貨運量概況','汽車貨運噸數(百萬公噸)'],
        ['SCC','機械出口值','','機械貨品別出口值','機械出口值_(2)機械(百萬美元)'],
        ['SCC','營造工程物價指數','','營造工程物價指數','營造工程總指數'],
        # ['SCC','製造業銷售量指數','','景氣指標及燈號','製造業銷售量指數(Index 2021=100)'],
        ['SCC','住宅類使照核發數','','8.5-核發建築物使用執照按用途別分','使用執照_住宅類_住宅_宅數'],
        ['SCC','住宅類建照核發數','','8.1-核發建築物建造執照按用途別分','建造執照_住宅類_住宅_宅數'],
        ['SCC','建物買賣移轉登記件數','','4.5-辦理建物所有權登記','移轉登記_買賣_棟數'],
        ['SCC','批發、零售、餐飲業營業額(NTD/B)','','景氣指標及燈號','批發、零售及餐飲業營業額(十億元)'],
        ['SCC','外銷訂單(USD/M)','總計','外銷訂單','外銷訂單_合計'],
        ['SCC','外銷訂單(USD/M)','電子業','外銷訂單','外銷訂單_電子業'],
        ['SCC','外銷訂單(USD/M)','非電子業','外銷訂單','外銷訂單_非電子業'],
        ['SCC','工業及服務業加班工時','','僱員工每人每月平均工時','員工工時_加班工時'],
        ['SCC','失業率','','失業率','失業率_總計'],
        ['SCC','勞雇雙方協商減少工時實施人數_月底','','勞雇雙方協商減少工時概況','減少工時_實施人數_月底'],
        ['SCC','製造業採購經理人指數(PMI)','','製造業採購經理人指數PMI','製造業PMI'],
        ['SCC','非製造業採購經理人指數(NMI)','','非製造業經理人指數NMI','臺灣非製造業NMI(%)'],
    ]
    mapping = pd.DataFrame(mapping_data, columns=['公司別','指標項目','指標類型','資料來源','資料名稱'])
    result_dir = get_latest_result_folder()
    dfs = read_all_excels(result_dir)
    long_df = build_long_table(dfs)
    if long_df.empty:
        print('No valid data to merge.')
        return
    date_tag = datetime.now().strftime('%Y%m%d')
    output_dir = os.path.join('./data', date_tag)
    os.makedirs(output_dir, exist_ok=True)
    template_path = find_update_template(current_date=date_tag)
    out_path = os.path.join(output_dir, f'總經資料更新_{date_tag}.xlsx')
    update_columns = update_macro_workbook(template_path, long_df, mapping, out_path)
    print(f'已依 {os.path.basename(template_path)} 更新 {out_path}，月份：{update_columns}')

    

if __name__ == '__main__':
    main()
