# -*- coding: utf-8 -*-
r"""Offline real-Edge resolve-response race regression, current HTML template.
Run: .\venv\Scripts\python.exe test_playback_races.py
Synthetic data and intercepted requests only. No accounts or persistent profiles.
Media byte responses stay pending: assertions cover JS gates, NOT video decoding.
"""
import json
import sys
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN


class DeferredRoutes:
    def __init__(self, html):
        self.html = html
        self.resolves = []
        self.other = []

    def route(self, route):
        req = route.request
        parts = urlsplit(req.url)
        if req.url == ORIGIN:
            route.fulfill(status=200, content_type='text/html; charset=utf-8', body=self.html)
        elif parts.path == '/ping':
            route.fulfill(status=200, content_type='application/json', body='{}', headers={'Access-Control-Allow-Origin': '*'})
        elif parts.path == '/resolve':
            self.resolves.append((parse_qs(parts.query)['aweme_id'][0], route))
        elif req.resource_type == 'image':
            route.abort()
        elif req.resource_type == 'media':
            # Hold media, avoiding decoder errors/retries or fake playback events.
            self.other.append(route)
        else:
            route.fulfill(status=200, content_type='application/json', body='{}', headers={'Access-Control-Allow-Origin': '*'})

    def waiting(self, aid):
        return any(item[0] == aid for item in self.resolves)

    def deliver(self, aid, payload=None, reject=False, newest=False):
        matches = [i for i, item in enumerate(self.resolves) if item[0] == aid]
        index = matches[-1] if newest else matches[0]
        _, route = self.resolves.pop(index)
        if reject:
            route.abort('failed')
        else:
            payload = payload if payload is not None else dict(ok=True, kind='video', url=ORIGIN+'media/'+aid+'.mp4')
            route.fulfill(status=200, content_type='application/json', body=json.dumps(payload), headers={'Access-Control-Allow-Origin': '*'})


def main():
    html = fixture_html(3)
    results = []
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        context = browser.new_context(viewport={'width':1536, 'height':864}, service_workers='block')
        routes = DeferredRoutes(html)
        context.route('**/*', routes.route)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))

        def dispose_requests():
            page.goto('about:blank', wait_until='load')
            pending = [r for _, r in routes.resolves] + routes.other
            routes.resolves.clear()
            routes.other.clear()
            for route in pending:
                route.abort()
            page.evaluate('() => new Promise(resolve => setTimeout(resolve, 0))')

        def reset():
            dispose_requests()
            page.goto(ORIGIN, wait_until='load')
            page.wait_for_selector('#grid .card')
            page.click('.tab[data-tab=like]')

        def wait_request(aid):
            # Pump Playwright's event queue without introducing a race-sized sleep.
            for _ in range(100):
                if routes.waiting(aid):
                    return
                page.wait_for_timeout(10)
            raise AssertionError('resolve request did not arrive for synthetic '+aid)

        def settle():
            # A real browser task after fulfillment lets fetch/json promises drain.
            page.evaluate('() => new Promise(resolve => setTimeout(resolve, 0))')
            page.evaluate('() => new Promise(resolve => requestAnimationFrame(resolve))')

        def snapshot():
            return page.evaluate("""() => ({open:document.querySelector('#play').classList.contains('on'),
              text:document.querySelector('#ptext').textContent,
              videos:[...document.querySelectorAll('#play .screen video')].map(v=>v.dataset.aid),
              frames:document.querySelectorAll('#play .screen iframe').length,
              images:document.querySelectorAll('#play .screen img').length})""")

        def record(name, ok, evidence):
            results.append(bool(ok))
            print(('PASS ' if ok else 'FAIL ')+name+' '+json.dumps(evidence, ensure_ascii=False), flush=True)

        def open_item(aid):
            page.locator(f'#grid .card[data-id="{aid}"] .desc').click()
            page.wait_for_function('document.fullscreenElement===playBox')
            page.keyboard.press('m')

        def close_item():
            page.click('#plmore')
            page.click('#plclose')
            page.wait_for_function('!document.fullscreenElement')

        a, b = '300000000', '300000001'
        reset()
        open_item(a)
        wait_request(a)
        page.click('#plnext')
        wait_request(b)
        routes.deliver(b)
        settle()
        before = snapshot()
        routes.deliver(a)
        settle()
        after = snapshot()
        record('late A success cannot replace B after rapid next', before == after and after['videos'] == [b] and after['open'], dict(before=before, after=after))

        for outcome in ('success', 'unavailable', 'rejected'):
            reset()
            open_item(a)
            wait_request(a)
            close_item()
            before = snapshot()
            routes.deliver(a, payload={'ok':False, 'err':'cookie'} if outcome=='unavailable' else None, reject=outcome=='rejected')
            settle()
            after = snapshot()
            record('late '+outcome+' after close leaves screen empty', before == after and not after['open'] and after['videos'] == [] and after['frames'] == 0 and after['images'] == 0, dict(before=before, after=after))

        for outcome in ('unavailable', 'rejected'):
            reset()
            open_item(a)
            wait_request(a)
            page.click('#plnext')
            wait_request(b)
            routes.deliver(b)
            settle()
            before = snapshot()
            routes.deliver(a, payload={'ok':False, 'err':'cookie'}, reject=outcome=='rejected')
            settle()
            after = snapshot()
            record('late A '+outcome+' cannot replace B', before == after and after['videos'] == [b], dict(before=before, after=after))

        reset()
        open_item(a)
        wait_request(a)
        close_item()
        focus_before = page.locator('#grid .card.focus').get_attribute('data-id')
        open_item(a)
        # First request remains pending while reopening same id issues a new one.
        for _ in range(100):
            if sum(aid == a for aid, _ in routes.resolves) == 2:
                break
            page.wait_for_timeout(10)
        assert sum(aid == a for aid, _ in routes.resolves) == 2
        routes.deliver(a, payload={'ok':False, 'err':'cookie'})
        settle()
        stale = snapshot()
        record('old same-id session response ignored after reopen', stale['open'] and stale['videos'] == [] and stale['frames'] == 0, stale)
        routes.deliver(a)
        settle()
        current = snapshot()
        record('current same-id session resolves and retains grid focus', current['videos'] == [a] and current['open'] and page.locator('#grid .card.focus').get_attribute('data-id') == focus_before == a, current)
        # Reopen ABA, but settle the NEW session first, then the oldest success.
        reset()
        open_item(a)
        wait_request(a)
        close_item()
        open_item(a)
        for _ in range(100):
            if sum(aid == a for aid, _ in routes.resolves) == 2:
                break
            page.wait_for_timeout(10)
        assert sum(aid == a for aid, _ in routes.resolves) == 2
        routes.deliver(a, newest=True)
        settle()
        page.locator('#play .screen video').evaluate('(v) => { v.dataset.fixtureSession = "new"; }')
        routes.deliver(a)
        settle()
        current = snapshot()
        preserved = page.locator('#play .screen video').get_attribute('data-fixture-session') == 'new'
        record('old same-id success cannot replace resolved reopened session', preserved and current['videos'] == [a] and current['open'], dict(current=current, new_node_preserved=preserved))
        dispose_requests()
        record('no browser JavaScript errors', not errors, dict(count=len(errors)))
        browser.close()
    print(f'RESULT {sum(results)}/{len(results)} passed; JS/resolve gates only; media decoding not exercised')
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main())
