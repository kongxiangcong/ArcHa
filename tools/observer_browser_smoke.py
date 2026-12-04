"""Real HTTP/browser acceptance for topic observation. Build web first."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from opc.observer.api import create_app
from opc.observer.demo import create_demo


def main():
    with tempfile.TemporaryDirectory(prefix='archa-observer-') as temporary:
        root = Path(temporary)
        subprocess.run([sys.executable, '-m', 'opc', 'init', '-p', str(root), '--topic', 'research', '--goal', 'Check evidence', '--max-rounds', '1'], check=True, capture_output=True)
        with socket.socket() as socket_:
            socket_.bind(('127.0.0.1', 0))
            port = socket_.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_app(root, control=True), host='127.0.0.1', port=port, log_level='warning'))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert time.monotonic() < deadline
                time.sleep(.02)
            origin = f'http://127.0.0.1:{port}'
            with urlopen(origin + '/api/observer/v1/topics') as response:
                data = json.load(response)
            assert data['topics'][0]['topic'] == 'research', data
            print('PASS topic HTTP discovery')
            create_demo(root)
            with urlopen(origin + '/api/observer/v1/topics') as response:
                demo_topics = json.load(response)['topics']
            assert any(item['topic'] == 'evidence-demo' for item in demo_topics), demo_topics
            with urlopen(origin + '/api/observer/v1/topics/evidence-demo') as response:
                demo = json.load(response)
            assert demo['status'] == 'BUDGET_EXHAUSTED' and demo['activity'] == 'idle'
            assert demo['rounds'][0]['completed']
            print('PASS new-format offline demo through same HTTP')
            worker = root / 'worker.py'
            worker.write_text(r"""import pathlib, sys, time
role, state, output, root = sys.argv[1:]
state, output, root = map(pathlib.Path, (state, output, root))
if state == output: role = 'expert_finalize'
print('x' * 270000, flush=True)
print(role + ' live stdout', flush=True)
print(role + ' live stderr', file=sys.stderr, flush=True)
while not (root / ('release-' + role)).exists(): time.sleep(.05)
if role == 'expert_finalize': sys.exit(9)
if role == 'expert':
    state.write_text('Current evidence remains uncertain.\n')
    (state.parent / 'decision.json').write_text('{"status":"IN_PROGRESS"}')
else:
    (output.parent / 'outcome.json').write_text('{"kind":"diagnostic"}')
output.write_text('# ' + role + ' material\n\n[Original](../../../../../evidence.md)')
""")
            config = {role: {'provider': 'custom', 'command': [sys.executable, str(worker), role, '{state_file}', '{output_file}', str(root)], 'timeout_seconds': 60} for role in ('expert', 'executor')}
            (root / '.archa/workers.json').write_text(json.dumps(config))
            process = subprocess.Popen([sys.executable, '-m', 'opc', 'run', '-p', str(root), '--topic', 'research'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            from playwright.sync_api import sync_playwright, expect
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, args=['--no-sandbox'])
                page = browser.new_page()
                page.goto(origin + '?topic=research')
                def button(name):
                    return page.get_by_role('button', name=name, exact=True)

                def tab(name):
                    return page.get_by_role('tab', name=name, exact=True)

                def trace(lane, raw=False):
                    button(f'Step 01 {lane} 动作时间线').click()
                    if raw:
                        tab('原始日志').click()

                summary = page.get_by_label('专题运行态摘要')
                expect(page.get_by_role('heading', name='research')).to_be_visible()
                expect(summary).to_contain_text('运行中')
                expect(page.get_by_role('dialog')).to_have_count(0)
                trace('Expert', raw=True)
                expect(page.get_by_label('角色原始日志')).to_contain_text('expert live stderr')
                expect(page.get_by_label('角色原始日志')).to_contain_text('expert live stdout')
                expect(page.get_by_label('调用事件')).to_have_count(0)
                tab('动作时间线').click()
                expect(page.get_by_label('调用事件')).to_contain_text('started')
                expect(page.get_by_label('调用事件')).to_contain_text('custom')
                assert process.poll() is None, 'must observe stdout while worker is alive'
                (root / 'release-expert').touch()
                button('关闭材料').click()
                trace('Executor', raw=True)
                expect(page.get_by_label('角色原始日志')).to_contain_text('executor live stderr', timeout=10000)
                expect(button('Step 01 探针')).to_contain_text('expert material')
                (root / 'release-executor').touch()
                button('关闭材料').click()
                expect(button('Step 01 探针')).to_contain_text('收尾消化')
                trace('Expert', raw=True)
                expect(page.get_by_label('角色原始日志')).to_contain_text('expert_finalize live stderr', timeout=10000)
                (root / 'release-expert_finalize').touch()
                assert process.wait(timeout=10) != 0
                expect(summary).to_contain_text('执行中断')
                expect(page.get_by_role('alert')).to_contain_text('exited with code 9')
                expect(page.get_by_label('角色原始日志')).to_contain_text('expert_finalize live stdout')
                (root / 'release-expert_finalize').unlink()
                process = subprocess.Popen([sys.executable, '-m', 'opc', 'run', '-p', str(root), '--topic', 'research'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                expect(summary).to_contain_text('运行中')
                button('关闭材料').click()
                button('停止执行').click()
                assert process.wait(timeout=15) != 0
                expect(summary).to_contain_text('执行中断')
                expect(page.get_by_role('alert')).to_contain_text('interrupted')
                expect(page.get_by_label('调用事件')).to_have_count(0)
                trace('Expert')
                expect(page.get_by_label('调用事件')).to_contain_text('cancelled')
                step = root / '.archa/topics/research/steps/step-01'
                button('1 · 调用').click()
                expect(page.get_by_label('调用事件')).to_contain_text('exit_code=9')
                button('退出与发布回执').click()
                expect(page.get_by_role('tabpanel', name='正文')).to_contain_text('exited with code 9')
                tab('动作时间线').click()
                button('2 · 调用').click()
                expect(page.get_by_label('调用事件')).to_contain_text('cancelled')
                finalize_attempt = sorted((step / '.attempts').glob('*-expert_finalize'))[-1]
                def publish_trace(label, count):
                    log = finalize_attempt / 'worker.log'
                    temporary_log = step / '.trace-log.tmp'
                    temporary_log.write_text(label + ' raw log\n')
                    temporary_log.replace(log)
                    events = finalize_attempt / 'worker.events.jsonl'
                    temporary_events = step / '.trace-events.tmp'
                    temporary_events.write_text(''.join(json.dumps(dict(seq=n, ts=label, kind='lifecycle', title='started' if n == 1 else label + str(n), status='running', detail=label)) + '\n' for n in range(1, count + 1)))
                    temporary_events.replace(events)
                publish_trace('old', 100)
                expect(page.get_by_label('调用事件').locator('li')).to_have_count(100)
                button('Expert · 收尾消化').focus()
                page.evaluate('window.traceSelect = document.activeElement; window.traceDrawer = document.querySelector("#material-reader")')
                for label, count in [('short', 3), ('long', 205)]:
                    publish_trace(label, count)
                    expect(page.get_by_label('调用事件').locator('li')).to_have_count(count)
                    expect(page.get_by_label('调用事件').locator('li').first).to_contain_text(label)
                    assert page.evaluate('document.activeElement === window.traceSelect && document.querySelector("#material-reader") === window.traceDrawer')
                    expect(button('Expert · 收尾消化')).to_have_attribute('aria-pressed', 'true')
                page.context.set_offline(True)
                publish_trace('lost', 4)
                publish_trace('current', 5)
                page.context.set_offline(False)
                page.evaluate('dispatchEvent(new Event("online"))')
                expect(page.get_by_label('调用事件').locator('li')).to_have_count(5)
                expect(page.get_by_label('调用事件')).not_to_contain_text('lost')
                tab('原始日志').click()
                expect(page.get_by_label('角色原始日志')).to_have_text('current raw log\n')
                for label in ('a', 'a longer replacement'):
                    publish_trace(label, 2)
                    expect(page.get_by_label('角色原始日志')).to_have_text(label + ' raw log\n')
                publish_trace('current', 5)
                expect(page.get_by_label('角色原始日志')).to_have_text('current raw log\n')
                (step / '.expert_revise.log').write_text('legacy raw evidence')
                button('Expert · 调整探针').click()
                tab('动作时间线').click()
                expect(page.get_by_text('此调用无结构化事件', exact=True)).to_be_visible()
                tab('原始日志').click()
                expect(page.get_by_label('角色原始日志')).to_have_text('legacy raw evidence')
                for replacement in ('same-size evidence!', 'a longer replacement without events'):
                    temp = step / '.replacement'
                    temp.write_text(replacement)
                    temp.replace(step / '.expert_revise.log')
                    expect(page.get_by_label('角色原始日志')).to_have_text(replacement)
                assert not (step / '.expert_revise.events.jsonl').exists()
                button('Executor').click()
                tab('动作时间线').click()
                expect(page.get_by_label('调用事件')).to_contain_text('completed')
                page.reload()
                expect(page.get_by_role('dialog')).to_have_count(0)
                trace('Expert')
                expect(page.get_by_label('调用事件').locator('li')).to_have_count(5)
                tab('原始日志').click()
                expect(page.get_by_label('角色原始日志')).to_have_text('current raw log\n')
                print('PASS L2 lifecycle, 200 pagination, short/long reset, role switch, reconnect, refresh and focus')
                # Original project material, HTML safety, navigation and path boundaries.
                (root / 'evidence.md').write_text('# Original evidence\n\n```python\nimport pathlib\n```\n\n<script>window.__pwned = true</script>\n\n[Raw HTML](raw.html)\n\n[Second](other/second.md)\n\n' + ('Original evidence paragraph. ' * 20 + '\n\n') * 600 + '\nEND OF ORIGINAL')
                (root / 'raw.html').write_text('<script>window.__pwned = true</script>')
                (root / 'escape').symlink_to('/etc/passwd')
                page.get_by_role('button', name='关闭材料').click()
                button('Step 01 实验结果').click()
                page.get_by_role('button', name='Original', exact=True).click()
                expect(page.get_by_role('heading', name='Original evidence')).to_be_visible()
                expect(page.locator('.code-keyword')).to_have_text('import')
                # Hold a real paginated HTTP response while navigating to another material.
                (root / 'other').mkdir()
                (root / 'other/second.md').write_text('# Second material\n\n[Child](child.md)')
                (root / 'other/child.md').write_text('# Correct relative child')
                pending = []
                def hold_page(route):
                    pending.append((route, route.fetch()))
                page.route('**/materials?path=*evidence.md&offset=262144', hold_page)
                with page.expect_request('**/materials?path=*evidence.md&offset=262144'):
                    page.get_by_role('button', name='读取更多').click()
                page.get_by_role('button', name='Second', exact=True).click()
                expect(page.get_by_role('heading', name='Second material')).to_be_visible()
                assert len(pending) == 1
                with page.expect_response('**/materials?path=*evidence.md&offset=262144'):
                    pending[0][0].fulfill(response=pending[0][1])
                page.evaluate('async () => { await new Promise(requestAnimationFrame); await new Promise(requestAnimationFrame); }')
                expect(page.get_by_role('heading', name='Second material')).to_be_visible()
                expect(page.locator('#material-reader')).not_to_contain_text('END OF ORIGINAL')
                page.get_by_role('button', name='Child', exact=True).click()
                expect(page.get_by_role('heading', name='Correct relative child')).to_be_visible()
                page.unroute('**/materials?path=*evidence.md&offset=262144', hold_page)
                page.get_by_role('button', name='关闭材料').click()
                button('Step 01 实验结果').click()
                page.get_by_role('button', name='Original', exact=True).click()
                expect(page.get_by_role('heading', name='Original evidence')).to_be_visible()
                page.get_by_role('button', name='读取更多').click()
                expect(page.locator('#material-reader')).to_contain_text('END OF ORIGINAL')
                page.get_by_role('button', name='Raw HTML', exact=True).focus()
                page.evaluate('window.materialLink = document.activeElement')
                page.wait_for_timeout(1600)  # Cross UI clock and observer polling.
                assert page.evaluate('window.materialLink.isConnected && document.activeElement === window.materialLink'), 'material link lost DOM identity or focus across polling'
                page.get_by_role('button', name='复制路径').focus()
                page.locator('#material-reader').evaluate('(el) => el.scrollTop = 300')
                page.wait_for_timeout(1600)  # Cross scheduled refreshes while reading a long original.
                assert page.locator('#material-reader').evaluate('(el) => el.scrollTop') == 300
                assert page.evaluate('document.activeElement.textContent') == '复制路径'
                page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
                page.get_by_role('button', name='复制路径').click()
                expect(page.get_by_role('button', name='已复制路径')).to_be_visible()
                assert page.evaluate('navigator.clipboard.readText()').endswith('evidence.md')
                page.get_by_role('button', name='Raw HTML', exact=True).click()
                expect(page.locator('#material-reader pre')).to_contain_text('<script>')
                assert page.evaluate('window.__pwned') is None
                from urllib.parse import urlencode
                for denied in ('../outside', '/etc/passwd', 'escape', '.archa/workers.json', '.git/config', '.archa/topics/research/steps/step-01/.staging.expert/STATE.md'):
                    response = page.request.get(origin + '/api/observer/v1/materials?' + urlencode({'path': denied}))
                    assert response.status == 403, (denied, response.status)
                staging = root / '.archa/topics/research/steps/step-01/.staging.expert'
                staging.mkdir(exist_ok=True)
                (staging / 'untouched').write_text('Keep failed staging')
                for _ in range(3):
                    assert page.request.get(origin + '/api/observer/v1/topics/research').ok
                assert (staging / 'untouched').read_text() == 'Keep failed staging'
                assert (finalize_attempt / 'prompt.md').read_text().startswith('Role: expert_finalize')
                page.get_by_role('button', name='复制路径').focus()
                page.locator('#material-reader').evaluate('(el) => {el.scrollTop = 30; el.dataset.before = String(el.scrollTop)}')
                expect(summary).to_contain_text('执行中断')
                page.wait_for_timeout(1600)  # Cross two scheduled UI refreshes, not a process-state wait.
                assert page.evaluate('document.activeElement.textContent') == '复制路径'
                assert page.locator('#material-reader').evaluate('(el) => el.scrollTop === Number(el.dataset.before)')
                page.keyboard.press('Escape')
                expect(page.get_by_role('dialog')).to_have_count(0)
                assert page.evaluate('document.activeElement.getAttribute("aria-label") === "Step 01 实验结果"')
                page.get_by_label('主题', exact=True).select_option('dark')
                assert page.locator('html').get_attribute('data-theme') == 'dark'
                page.reload()
                expect(page.get_by_label('主题', exact=True)).to_have_value('dark')
                zoom = page.get_by_role('button', name='Zoom In', exact=True)
                assert zoom.evaluate('(el) => getComputedStyle(el).backgroundColor === getComputedStyle(document.querySelector("select")).backgroundColor')
                page.set_viewport_size({'width': 390, 'height': 844})
                expect(page.get_by_label('探索轮次', exact=True)).to_be_visible()
                assert button('Step 01 Expert 动作时间线').bounding_box()['height'] >= 44
                button('专题导航').click()
                page.keyboard.press('Escape')
                expect(button('专题导航')).to_be_focused()
                expect(button('专题导航')).to_have_attribute('aria-expanded', 'false')
                page.get_by_role('button', name='专题导航', exact=True).click()
                expect(page.get_by_label('专题导航', exact=True)).to_be_visible()
                page.emulate_media(reduced_motion='reduce')
                page.get_by_role('button', name='GOAL.md', exact=False).click()
                assert page.get_by_role('dialog').evaluate('(el) => el.getBoundingClientRect().width') <= 390
                assert page.get_by_role('dialog').evaluate('(el) => getComputedStyle(el).transitionDuration') == '0s'
                page.keyboard.press('Shift+Tab')
                assert page.get_by_role('dialog').evaluate('el => el.contains(document.activeElement)')
                page.keyboard.press('Tab')
                expect(button('关闭材料')).to_be_focused()
                page.keyboard.press('Escape')
                expect(button('专题导航')).to_be_focused()
                expect(page.get_by_role('dialog')).to_have_count(0)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.reload()
                page.keyboard.press('Tab')
                assert page.evaluate('document.activeElement.tagName') == 'A'
                page.keyboard.press('Enter')
                expect(page.get_by_role('main')).to_be_focused()
                assert page.get_by_role('button', name='暂停').count() == 0
                # A second topic exercises actual controls and Worker subprocesses.
                subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'skills/archa-discuss/scripts/initialize.py'), '--project', str(root)], check=True, capture_output=True)
                launcher = root / '.archa/archa.py'
                subprocess.run([sys.executable, str(launcher), 'init', '-p', str(root), '--topic', 'debug', '--goal', 'Inspect hypothesis evidence', '--max-rounds', '3'], check=True, capture_output=True)
                worker.write_text(r"""import pathlib, sys, time
role, state, output, topic = sys.argv[1:]
state, output, topic = map(pathlib.Path, (state, output, topic))
text = sys.stdin.read()
print(role + ' diagnostic output', flush=True)
if 'Role: expert_revise' in text:
    assert '<current_probe>' in text and 'Measure the exact integer sum.' in text
    assert '<user_direction>' in text and 'Focus on negative integers' in text
    time.sleep(2)
    state.write_text('Measure integer precision under the revised conditions.')
    (state.parent / 'decision.json').write_text('{"status":"IN_PROGRESS"}')
    output.write_text('# Revised probe\n\nMeasure negative integer sums.')
    sys.exit(0)
if role == 'expert':
    state.write_text('The exact integer sum remains the comparison reference.')
    if state == output:
        (state.parent / 'decision.json').write_text('{"status":"BUDGET_EXHAUSTED"}')
        sys.exit(0)
    (state.parent / 'decision.json').write_text('{"status":"IN_PROGRESS"}')
    output.write_text('# Hypothesis and evidence\n\nHypothesis: float conversion loses integer precision.\n\nEvidence: baseline input 9007199254740993 produced 9007199254740992.\n\n## Probe design\n\nMeasure the exact integer sum.')
else:
    expected = 'Measure negative integer sums.' if 'step-01' in output.parts else 'Measure the exact integer sum.'
    assert expected in text
    (output.parent / 'outcome.json').write_text('{"kind":"diagnostic"}')
    output.write_text('Observed negative integer mismatch from revised probe. layer_cycles=120, vs 基线 −20%, PASS.')
""")
                (root / '.archa/workers.json').write_text(json.dumps({role: {
                    'provider': 'custom',
                    'command': [sys.executable, str(worker), role, '{state_file}', '{output_file}', '{topic_dir}'],
                    'timeout_seconds': 10,
                } for role in ('expert', 'executor')}))
                page.set_viewport_size({'width': 1280, 'height': 800})
                page.goto(origin + '?topic=debug')
                page.get_by_label('探针断点调试', exact=True).check()
                page.get_by_role('button', name='继续', exact=True).click()
                expect(summary).to_contain_text('探针断点等待', timeout=10000)
                button('Step 01 探针').click()
                expect(page.get_by_role('heading', name='Hypothesis and evidence')).to_be_visible()
                expect(page.get_by_role('dialog')).to_contain_text('Hypothesis: float conversion loses integer precision.')
                expect(page.get_by_role('dialog')).to_contain_text('Evidence: baseline input 9007199254740993 produced 9007199254740992.')
                endpoint = origin + '/api/observer/v1/topics/debug'
                assert page.request.get(endpoint).json()['completed_rounds'] == 0
                page.reload()
                expect(summary).to_contain_text('探针断点等待')
                assert page.request.get(endpoint).json()['completed_rounds'] == 0
                trace('Expert', raw=True)
                expect(page.locator('pre').filter(has_text='expert diagnostic output')).to_be_visible()
                page.get_by_role('button', name='关闭材料').click()
                page.get_by_role('button', name='GOAL.md', exact=False).click()
                expect(page.locator('#material-reader')).to_contain_text('Inspect hypothesis evidence')
                page.get_by_role('button', name='关闭材料').click()
                button('反馈修订').click()
                page.get_by_label('当前探针方向意见', exact=True).fill('Focus on negative integers')
                page.get_by_role('button', name='提交意见并重拟', exact=True).click()
                expect(button('Step 01 探针')).to_contain_text('Expert · 调整探针')
                expect(button('Step 01 探针')).to_contain_text('Revised probe', timeout=10000)
                expect(summary).to_contain_text('探针断点等待')
                revised = page.request.get(endpoint).json()
                assert revised['completed_rounds'] == 0 and revised['max_rounds'] == 3
                button('Step 01 探针').click()
                page.get_by_role('button', name='feedback.md', exact=True).click()
                expect(page.locator('#material-reader')).to_contain_text('Focus on negative integers')
                tab('动作时间线').click()
                button('Expert · 调整探针').click()
                tab('动作时间线').click()
                expect(page.get_by_label('调用事件')).to_contain_text('completed')
                expect(page.get_by_label('调用事件')).to_contain_text('role=expert_revise')
                tab('原始日志').click()
                expect(page.get_by_label('角色原始日志')).to_contain_text('expert diagnostic output')
                page.get_by_role('button', name='关闭材料').click()
                button('反馈修订').click()
                page.get_by_label('当前探针方向意见', exact=True).fill('Unsent direction for round one')
                page.get_by_role('button', name='批准继续', exact=True).click()
                expect(button('Step 02 探针')).to_contain_text('Hypothesis and evidence', timeout=10000)
                expect(button('Step 01 实验结果')).to_contain_text('layer_cycles 120')
                expect(button('Step 01 实验结果')).to_contain_text('vs 基线 −20%')
                expect(button('Step 01 实验结果')).to_contain_text('PASS')
                expect(summary.get_by_role('img')).to_be_visible()
                button('反馈修订').click()
                expect(page.get_by_label('当前探针方向意见', exact=True)).to_have_value('')
                detail = page.request.get(endpoint).json()
                assert detail['completed_rounds'] == 1 and detail['probe_breakpoint'] and detail['error'] is None
                assert detail['execution'] is None
                result = next(item for item in detail['rounds'][0]['materials'] if item['name'] == 'result.md')
                assert 'Observed negative integer mismatch' in page.request.get(origin + '/api/observer/v1/materials', params={'path': result['path']}).json()['text']
                page.get_by_label('当前探针方向意见', exact=True).fill('Unsent direction for round two')
                subprocess.run([sys.executable, str(launcher), 'resume', '-p', str(root), '--topic', 'debug'], check=True, capture_output=True, timeout=15)
                expect(button('Step 03 探针')).to_contain_text('Hypothesis and evidence', timeout=10000)
                button('反馈修订').click()
                expect(page.get_by_label('当前探针方向意见', exact=True)).to_have_value('')
                page.get_by_label('当前探针方向意见').fill('Keep this draft across screen sizes')
                page.set_viewport_size({'width': 390, 'height': 844})
                expect(page.get_by_label('探索轮次', exact=True)).to_be_visible()
                expect(page.get_by_label('当前探针方向意见')).to_have_value('Keep this draft across screen sizes')
                assert button('批准继续').bounding_box()['height'] >= 44
                assert button('Step 03 探针').locator('strong').evaluate('el => el.getBoundingClientRect().height') >= 16
                assert page.get_by_label('当前探针方向意见').bounding_box()['height'] >= 44
                page.set_viewport_size({'width': 1280, 'height': 800})
                flow = page.locator('.react-flow')
                expect(flow).to_be_visible()
                assert page.locator('.lanes').evaluate('(el) => el.getBoundingClientRect().bottom <= document.querySelector(".react-flow").getBoundingClientRect().top')
                for n in (1, 2):
                    previous = flow.locator(f'.react-flow__node[data-id="{n}-executor"]').bounding_box()
                    following = flow.locator(f'.react-flow__node[data-id="{n+1}-expert"]').bounding_box()
                    assert previous['y'] + previous['height'] < following['y']
                # An interrupted publication is recoverable under the backend writer lock.
                commit = root / '.archa/topics/debug/steps/step-03/.staging.commit'
                commit.mkdir()
                (commit / 'probe.md').write_text('Measure the exact integer sum.')
                expect(summary).to_contain_text('发布中')
                expect(button('批准继续')).to_have_count(0)
                expect(button('反馈修订')).to_have_count(0)
                expect(page.get_by_label('追加轮数')).to_be_disabled()
                button('恢复未完成的发布并继续').click()
                expect(summary).to_contain_text('轮数耗尽', timeout=10000)
                assert page.request.get(endpoint).json()['error'] is None
                assert not commit.exists()
                # Switch topics and inspect budget controls on the exhausted demo topic.
                page.get_by_role('navigation', name='探索专题列表').get_by_role('button', name='evidence-demo').click()
                expect(page).to_have_url(origin + '/?topic=evidence-demo')
                expect(summary).to_contain_text('轮数耗尽')
                expect(button('继续')).to_be_disabled()
                page.get_by_label('追加轮数').fill('1')
                expect(button('追加并继续')).to_be_enabled()
                button('Step 01 实验结果').click()
                page.locator('.react-flow__pane').click(position={'x': 20, 'y': 90})
                expect(page.get_by_role('dialog')).to_have_count(0)
                browser.close()
                print('PASS browser debug: enable, refresh, diagnostics, submit direction, revise without budget use, execute revised probe, clear unsent direction after browser and CLI advance')
            print('PASS browser: live role logs, finalize failure, interruption, safe materials, read-only polling, theme, mobile and keyboard')
        finally:
            if 'process' in locals() and process.poll() is None:
                subprocess.run([sys.executable, '-m', 'opc', 'stop', '-p', str(root), '--topic', 'research'], capture_output=True, timeout=15)
                process.wait(timeout=10)
            if (root / '.archa/topics/debug').exists():
                subprocess.run([sys.executable, '-m', 'opc', 'stop', '-p', str(root), '--topic', 'debug'], capture_output=True, timeout=15)
            server.should_exit = True
            thread.join(10)


if __name__ == '__main__':
    main()
