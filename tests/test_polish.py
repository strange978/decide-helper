"""Offline regression matrix for the approved first-principles polish."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import discover_env as de
import fetch_benchmarks as fb


class DiscoveryPolish(unittest.TestCase):
    def test_frontmatter_comments(self):
        fm = de.parse_frontmatter('---\nname: x # c\ndescription: C# guide\ntags: ["a, b", "c",]\n---')
        self.assertEqual(fm, {'name': 'x', 'description': 'C# guide', 'tags': ['a, b', 'c']})

    def test_frontmatter_quoted_false(self):
        fm = de.parse_frontmatter('---\nname: x\ndisable-model-invocation: "false"\n---')
        self.assertEqual(de._classify_skill(fm, 'x', 'global', Path('x/SKILL.md'), 'unknown')['invocation_mode'], 'auto')

    def test_frontmatter_block(self):
        for head in ('>', '>-', '>+', '|', '|-', '|+', '|2', '>2-'):
            with self.subTest(head=head):
                val = de.parse_frontmatter('---\ndescription: '+head+'\n  a # literal\n  b\n---')['description']
                self.assertIn('a # literal', val)
                self.assertEqual(val.endswith('\n'), '-' not in head)

    def test_sensitive_names(self):
        for name in ('auth.json', '.env.local', 'credentials.json', 'tokens.json', 'secrets.json', 'oauth.json', 'a.pem', 'a.key', 'a.p12', 'a.pfx'):
            self.assertTrue(de._is_forbidden_path(Path(name)), name)

    def test_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); target = root / 'auth.json'; target.write_text('secret')
            link = root / 'SKILL.md'
            try: link.symlink_to(target)
            except OSError as exc: self.skipTest(str(exc))
            self.assertIsNone(de._safe_read_text(link, []))

    def test_size_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'large.md'; p.write_bytes(b'a'*(4*1024*1024+1)); warnings=[]
            self.assertIsNone(de._safe_read_text(p, warnings)); self.assertIn('oversized', warnings[0])

    def test_signals(self):
        for agent, names in de.SIGNAL_GROUPS:
            for name in names:
                got = de.detect_agent(env={name:'1'})
                self.assertEqual(got['agent'], agent); self.assertEqual(got['signals'], [name])
        self.assertEqual(de.detect_agent('all')['agent'], 'unknown')

    def test_hints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'.claude').mkdir()
            self.assertEqual(de.detect_agent(env={}, home=root)['hint_agents'], ['claude_code'])

    def test_legacy_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); p=de.write_starter_profile(root)
            data=json.loads(p.read_text()); data.pop('is_template'); p.write_text(json.dumps(data))
            got=de.discover_models('antigravity', root)
            self.assertTrue(got['profile_is_template']); self.assertEqual(got['models'], [])

    def test_template_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); p=de.write_starter_profile(root); data=json.loads(p.read_text())
            data['agents']['antigravity'][0]['id']='confirmed'; p.write_text(json.dumps(data))
            self.assertEqual(de.discover_models('antigravity', root)['coverage'], 'complete')

    def test_init_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            for expected in (True, False):
                proc=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/discover_env.py'),'--home',tmp,'--init-profile','--json'],capture_output=True)
                self.assertEqual(proc.returncode,0,proc.stderr); self.assertEqual(json.loads(proc.stdout)['created'],expected)

    def test_toml_comments(self):
        with mock.patch.object(de, 'tomllib', None):
            self.assertEqual(de._parse_simple_toml('model = "a#b" # comment\n'), {'model':'a#b'})

    def test_self_name(self):
        self.assertTrue(de._classify_skill({'name':'Guide'},'x','global',Path('x/SKILL.md'),'unknown')['is_self'])


class BenchmarkPolish(unittest.TestCase):
    def test_identity_matrix(self):
        for q,c,expected in [('gpt-4o-mini','GPT-4o mini','exact'),('o3','o3-mini',None),('o3','gpt-4o-3',None),('deepseek-r1','deepseek-r1-distill-7b',None),('magpie/apikeyfan/gemini-4-neon','Gemini 4 Neon','exact'),('claude-opus-4-6','Claude Opus 4.6 (Adaptive Reasoning)','normalized')]:
            with self.subTest(q=q,c=c): self.assertEqual(fb._match_model_record(q,c),expected)

    def test_domain_boundaries(self):
        for text,domain in [('Fix the build script on Linux','coding'),('Analyze why the test suite is flaky on tmux','coding'),('Optimize SQL query latency for rapid lookup','coding'),('Add a milestone report to README','writing'),('重构项目里的认证刷新逻辑，解决并发竞态问题','coding'),('write documentation for the API','writing'),('调整前端页面组件的 CSS 布局','frontend'),('generate a video with text-to-video model','media')]:
            with self.subTest(text=text): self.assertEqual(fb.infer_task_domain(text)['task_domain'],domain)

    def test_composite(self):
        got=fb.infer_task_domain('refactor the React frontend component and fix the API bug')
        self.assertEqual(got['task_domain'],'coding'); self.assertTrue(got['is_composite']); self.assertEqual(got['secondary_domain'],'frontend')

    def test_component_tokens(self):
        models=[{'evaluations':{'barcode_reading':90,'frontiercode_aa_2':60}}]*3
        self.assertEqual(fb._discover_aa_component_metric(models,('code','coding','frontiercode')), 'frontiercode_aa_2')

    def test_component_sparse(self):
        models=[{'evaluations':{'terminal_bench_4':60}}, {'evaluations':{}}, {'evaluations':{}}]
        self.assertIsNone(fb._discover_aa_component_metric(models,('terminal',)))

    def test_declared_components(self):
        models=[{'evaluations':{'terminal_bench_4':60,'agent_test':70}}]*3
        self.assertEqual(fb._discover_aa_component_metric(models,('terminal',),['terminal_bench_4']), 'terminal_bench_4')

    def test_quality_floor(self):
        models=[{'name':'smart','evaluations':{'artificial_analysis_intelligence_index':82},'performance':{'median_output_tokens_per_second':60}}, {'name':'fast','evaluations':{'artificial_analysis_intelligence_index':22},'performance':{'median_output_tokens_per_second':450}}]
        got=fb.query_cache({'artificial_analysis':{'models':models}},task_domain='quick_edit')
        self.assertEqual(got['aa_top'][0]['name'],'smart'); self.assertAlmostEqual(got['aa_quality_floor'],59.04)

    def test_matched_field(self):
        cache={'artificial_analysis':{'models':[{'name':'Claude Opus 4.6 (High)','slug':'claude-opus-4-6','evaluations':{'coding':80}}]}}
        hit=fb.query_cache(cache,['claude-opus-4-6'],'coding')['matches']['claude-opus-4-6']['aa_primary'][0]
        self.assertEqual(hit['matched_field'],'slug'); self.assertEqual(hit['match_type'],'exact')

    def test_empty_categories(self):
        with mock.patch.object(fb,'_http_get_json',side_effect=AssertionError('network')):
            self.assertEqual(fb.fetch_lmarena([])['leaderboards'],{})

    def test_breaker(self):
        breaker=fb._MirrorBreaker(); self.assertFalse(breaker.tripped()); breaker.trip(); self.assertTrue(breaker.tripped())
