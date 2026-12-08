"""``python3 -m persistscope.semverify`` 命令行入口。"""

import argparse
import sys

from .runner import run, run_case_bundle
from .space import (ALPHABET_SIZE, DEEP_MAX_LEN, DEFAULT_MAX_LEN,
                    case_run_count, sequence_count, subspace_manifest)


def add_run_options(parser):
    parser.add_argument('--out', default='semverify-out',
                        help='报告与失败包输出目录（默认 semverify-out）')
    parser.add_argument('--max-len', type=int, default=DEFAULT_MAX_LEN,
                        help=f'穷举序列长度界（默认 {DEFAULT_MAX_LEN}）')
    parser.add_argument('--deep', action='store_true',
                        help=f'等价于 --max-len {DEEP_MAX_LEN}（{case_run_count(DEEP_MAX_LEN)} 例次）')
    parser.add_argument('--quick', action='store_true',
                        help='快速冒烟：--max-len 2，仍跑见证与 HTTP')
    parser.add_argument('--no-http', action='store_true', help='跳过真实 HTTP 层')
    parser.add_argument('--no-coverage', action='store_true', help='跳过行覆盖追踪')
    parser.add_argument('--no-selftest', action='store_true', help='跳过比对管线自检')
    parser.add_argument('--quiet', action='store_true', help='减少进度输出')


def build_parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m persistscope.semverify',
        description='稳界独立语义验证：独立 oracle + 有限子空间全量/见证核对 + HTTP 边界')
    add_run_options(parser)
    sub = parser.add_subparsers(dest='command')

    run_parser = sub.add_parser('run', help='运行完整语义验证（默认子命令）')
    add_run_options(run_parser)

    case_parser = sub.add_parser('case', help='单独复演一个失败包或空间用例 ID')
    case_parser.add_argument('input', help='失败包 JSON 路径，或 E-L<n>-<ord>@<setting> / Wnn@<setting>')
    case_parser.add_argument('--http', default=None,
                             help='可选：经运行中的 HTTP 服务（如 http://127.0.0.1:8764）复演')

    sub.add_parser('space', help='打印有限子空间公布信息与计数')
    sub.add_parser('selftest', help='只运行比对/失败管线自检')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or 'run'

    if command == 'space':
        manifest = subspace_manifest(DEFAULT_MAX_LEN)
        print(f"字母表大小 |A| = {ALPHABET_SIZE}")
        for length, count in manifest['sequence_counts_by_length'].items():
            print(f'  长度 {length}: {count} 条序列')
        print(f"长度界 L={DEFAULT_MAX_LEN} 时序列总数 {manifest['total_sequences']}，"
              f"设置例次 {manifest['total_exhaustive_case_runs']}")
        print(f"深度 L={DEEP_MAX_LEN} 时序列总数 {sequence_count(DEEP_MAX_LEN)}，"
              f"设置例次 {case_run_count(DEEP_MAX_LEN)}")
        print(f"见证序列 {manifest['witness_count']} 条；HTTP 代表 {len(manifest['http_witness_ids'])} 条")
        return 0

    if command == 'selftest':
        from .runner import run_selftest
        checks = run_selftest('semverify-out/selftest-cli')
        for check in checks:
            print(('PASS' if check['ok'] else 'FAIL'), check['name'], '-', check['detail'])
        return 0 if all(c['ok'] for c in checks) else 1

    if command == 'case':
        return run_case_bundle(args.input, http_url=args.http)

    # command == 'run'（含无子命令时的默认运行）
    max_len = DEEP_MAX_LEN if args.deep else (2 if args.quick else args.max_len)
    report = run(out_dir=args.out, max_len=max_len,
                 include_http=not args.no_http,
                 run_selftest_flag=not args.no_selftest,
                 with_coverage=not args.no_coverage,
                 progress=not args.quiet)
    print('')
    print(f"报告：{args.out}/report.md （机器可读：{args.out}/report.json）")
    if report['ok']:
        print(f"语义验证通过：E 层 {report['tiers']['exhaustive']['case_runs']} 例次全量比对、"
              f"W 层 {report['tiers']['witness']['case_runs']} 例次、"
              f"HTTP {report['tiers'].get('http', {}).get('passed', 0)} 项检查；"
              f"耗时 {report['duration_seconds']}s")
        return 0
    print(f"语义验证失败：分歧 {report['divergence_count']} 个；"
          f"首个分歧用例 {report['first_divergence']['case_id'] if report['first_divergence'] else '?'}",
          file=sys.stderr)
    for path in report['failure_bundles']:
        print(f'失败包（可单独复演）：{path}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
