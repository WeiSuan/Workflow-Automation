import subprocess
import sys
from datetime import datetime

def run_script(script):
    print(f'執行 {script}...')
    result = subprocess.run([sys.executable, script], check=True)
    print(f'{script} 執行完成')

def main():
    run_script('run_all_scrapers.py')
    run_script('run_all_preprocessors.py')
    run_script('unified_merge.py')
    print(f'全部流程執行完畢：{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')

if __name__ == '__main__':
    main()
