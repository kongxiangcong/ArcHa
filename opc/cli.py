"""Project-local topic commands."""
import argparse
import json
from pathlib import Path
import sys
from .core.workspace import TopicWorkspace
from .core.engine import TopicEngine


def main(argv=None):
    parser = argparse.ArgumentParser(prog='opc')
    sub = parser.add_subparsers(dest='command', required=True)
    for command in ('init', 'step', 'run', 'resume', 'revise', 'status', 'stop', 'report', 'check'):
        p = sub.add_parser(command)
        p.add_argument('-p', '--project', required=True)
        p.add_argument('--topic', required=True)
        if command in {'run', 'resume'}:
            p.add_argument('--debug-probes', action=argparse.BooleanOptionalAction, default=None,
                           help='pause before each probe; selection persists for this topic')
        if command == 'revise':
            p.add_argument('--feedback', required=True)
        if command == 'resume':
            p.add_argument('--add-rounds', type=int)
        if command == 'status':
            p.add_argument('--after-seq', type=int, help='read publication notifications after this sequence')
            p.add_argument('--timeout', type=float, help='maximum seconds to wait for publications (default: 0)')
        if command == 'init':
            p.add_argument('--git-worktrees', action='store_true',
                           help='isolate code-changing probes in detached Git worktrees')
            goal = p.add_mutually_exclusive_group()
            goal.add_argument('--goal', default='')
            goal.add_argument('--goal-file', type=Path)
            p.add_argument('--template', choices=('default', 'pim'), default='default')
            p.add_argument('--max-rounds', type=int, default=10)
    args = parser.parse_args(argv)
    try:
        workspace = TopicWorkspace(args.project, args.topic)
        if args.command == 'init':
            result = workspace.initialize(args.goal_file.read_text() if args.goal_file else args.goal, args.max_rounds, args.template,
                                          git_worktrees=args.git_worktrees)
        elif args.command == 'check':
            from .adapters.worker import configuration
            result = {'roles': list(configuration(workspace))}
        elif args.command == 'report':
            from .log import generate_report
            result = {'report': str(generate_report(Path(args.project), args.topic))}
        elif args.command == 'step':
            result = TopicEngine(args.project, args.topic).step()
        elif args.command == 'stop':
            from .core.topic_control import stop
            result = stop(workspace)
        elif args.command == 'run':
            result = TopicEngine(args.project, args.topic).run(args.debug_probes)
        elif args.command == 'revise':
            result = TopicEngine(args.project, args.topic).revise(args.feedback)
        elif args.command == 'resume':
            result = TopicEngine(args.project, args.topic).resume(args.add_rounds, args.debug_probes)
        elif args.after_seq is not None or args.timeout is not None:
            result = workspace.wait_for_publications(args.after_seq or 0, args.timeout or 0)
        else:
            result = workspace.status()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command in {'run', 'resume'}:
            if result['probe_breakpoint']:
                return 0
            return {'COMPLETED': 0, 'IN_PROGRESS': 3, 'BLOCKED': 4, 'BUDGET_EXHAUSTED': 5}[result['status']]
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print('opc: error: ' + str(exc), file=sys.stderr)
        return 2
