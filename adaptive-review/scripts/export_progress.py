import argparse
from validate_progress import load, save, run, check

def main():
    p=argparse.ArgumentParser()
    p.add_argument('source')
    p.add_argument('output')
    p.add_argument('--reviewed',action='store_true')
    args=p.parse_args()
    data=load(args.source)
    check(args.reviewed,'请先检查隐私、同题历史与自由文本中的答案，再传 --reviewed')
    save(data,args.output)

if __name__=='__main__':
    run(main)
