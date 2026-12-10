import os
import json
import traceback
from datetime import datetime
import importlib
import importlib.util
import time

# List of preprocessor modules and friendly names
PREPROCESSORS = [
    ("preprocess_motc", "交通部"),
    ("preprocess_moea", "經濟部能源署"),
    ("preprocess_mof", "財政部"),
    ("preprocess_ntc_index", "國發會"),
    ("preprocess_dgbas", "行政院主計處"),
    ("preprocess_moi", "內政部"),
    ("preprocess_ee520", "經濟部(EE520)"),
    ("preprocess_mol", "勞動部"),
    ("preprocess_cpx_ratio", "中央銀行"),
    ("preprocess_moeaea_electric_capacity", "經濟部能源署-太陽光電裝置容量"),
    ("preprocess_ndc_pmi_industry", "國發會-產業PMI"),
    ("preprocess_ndc_nmi_industry", "國發會-產業NMI"),
]

def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path

def run_all(output_dir='.'):
    date_tag = datetime.now().strftime('%Y%m%d')
    data_dir = os.path.join(output_dir, 'data', date_tag, 'result')
    ensure_dir(data_dir)
    log_dir = os.path.join(output_dir, 'logs', date_tag)
    ensure_dir(log_dir)
    log_path = os.path.join(log_dir, f'{date_tag}_processors_runlog.json')

    summary = {
        'date': date_tag,
        'results': []
    }

    processors_dir = os.path.join(output_dir, 'processors')
    for mod_name, friendly in PREPROCESSORS:
        entry = {'module': mod_name, 'friendly': friendly, 'status': 'not-started', 'error': None, 'elapsed_seconds': None, 'outputs': []}
        try:
            start = time.time()
            # Import module from processors folder
            spec = importlib.util.spec_from_file_location(mod_name, os.path.join(processors_dir, f'{mod_name}.py'))
            if spec is None:
                raise ImportError(f'Cannot find {mod_name}.py')
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Call main(date_tag) if available
            if hasattr(mod, 'main'):
                try:
                    mod.main(date_tag)
                    entry['status'] = 'success'
                except Exception as e:
                    entry['status'] = 'failed'
                    entry['error'] = str(e)
                    entry['traceback'] = traceback.format_exc()
            else:
                entry['status'] = 'no-main-function'
            end = time.time()
            entry['elapsed_seconds'] = round(end - start, 2)
        except Exception as e:
            entry['status'] = 'import-failed'
            entry['error'] = str(e)
            entry['traceback'] = traceback.format_exc()
        # Optionally, scan result folder for outputs
        result_folder = os.path.join(output_dir, 'data', date_tag, 'result')
        if os.path.exists(result_folder):
            entry['outputs'] = [os.path.join(result_folder, f) for f in os.listdir(result_folder) if mod_name.split('preprocess_')[-1] in f or mod_name.replace('preprocess_', '') in f or '(修正)' in f]
        summary['results'].append(entry)
        # Write incremental log after each module
        with open(log_path, 'w', encoding='utf-8') as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', '-o', default='.')
    parser.add_argument('--dry-run', action='store_true', help='Only import modules, do not execute main')
    args = parser.parse_args()

    res = run_all(output_dir=args.output)
    print('Run summary written to logs folder')
