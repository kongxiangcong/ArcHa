"""Domain-neutral topic templates."""
GOAL = '''# Goal
<!-- Keep shared rules here. Link existing instructions or put long commands and case tables in RUNBOOK.md. -->

## Objective
{goal}

## Scope

## Environment entry

## Completion criteria
'''
STATE = '''# Exploration State
STATUS: IN_PROGRESS
MAX_ROUNDS: {max_rounds}

<!-- Keep current findings, evidence paths, and key codebase anchors (file:lines) here. Leave past operations in their round. -->
## 1. Confirmed facts and scope

## 2. Mechanism model and explanations

## 3. Closed branches and conditions

## 4. Open questions and blockers

## 5. Latest cognitive update
'''

PIM_GOAL = GOAL + '''
## PIM investigation context (optional)
<!-- Identify the simulator, workload, hardware assumptions and correctness criteria. -->
'''


def goal_template(name):
    if name not in {'default', 'pim'}:
        raise ValueError('unknown topic template: ' + name)
    return PIM_GOAL if name == 'pim' else GOAL
