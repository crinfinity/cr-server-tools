#!/usr/bin/env python3
"""Actual project workflow with real Git/filesystem, simulated app runtimes/HTTP/WP.
No WordPress/SQL/server mutation. All writes are inside temporary fixtures.
"""
import importlib.util, json, os, pathlib, subprocess, tempfile, types, unittest
from unittest.mock import patch
P=pathlib.Path
ROOT=P(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('cr_project',ROOT/'lib/cr-web/project.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Fixture(m.Project):
    def __init__(self,*args): super().__init__(*args);self.calls=[];self.active='twentytwentyfive';self.fail_health=False
    def app(self,argv,cwd=None,capture=False,env=None,timeout=1800):
        args=list(map(str,argv));self.calls.append(args)
        if args[0]=='git':
            return subprocess.check_output(['git','-c','safe.directory=*']+args[1:],cwd=cwd or self.site,stderr=subprocess.DEVNULL,text=True).strip() if capture else subprocess.run(['git','-c','safe.directory=*']+args[1:],cwd=cwd or self.site,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True) and ''
        if args[0]=='node':return 'v22.23.2'
        if args[0]=='npm':
            if args[1]=='--version':return '10.9.8'
            if args[1:]==['run','build']:
                folder=P(cwd)/'assets/dist';(folder/'.vite').mkdir(parents=True);(folder/'app.js').write_text('validated app')
                (folder/'.vite/manifest.json').write_text(json.dumps({'app':{'file':'app.js'}}))
            return ''
        if '-r' in args:return 'cli' if 'PHP_SAPI' in args[-1] else '8.3.33'
        if args[0]==self.c['php_bin'] and len(args)>1 and args[1]=='/fixture/composer' and 'install' in args:
            v=P(cwd)/'vendor';v.mkdir();(v/'autoload.php').write_text('<?php // installed fixture')
        return ''
    def chown(self,path,mode):os.chmod(path,mode)
    def git_env(self):return {}
    def ensure_wpcli(self):pass
    def wp(self,args,skip=True,capture=False):
        self.calls.append(['wp']+args)
        if args[:2]==['theme','activate']:self.active=args[2]
        if args[:3]==['option','get','stylesheet']:return self.active
        if args[:2]==['user','list']:return '["admin@example.test"]'
        return ''
    def run(self,args,cwd=None,capture=False,timeout=120):
        self.calls.append(list(map(str,args)))
        if args[0]=='curl':
            if '.cr-web-private-' in str(args[-1]): self_test_path=self.site/str(args[-1]).rsplit('/',1)[-1]; assert self_test_path.stat().st_mode&0o777==0o644
            if self.fail_health and '.cr-web-private-' not in str(args[-1]):raise m.Stop('injected HTTP failure')
            return '403' if '.cr-web-private-' in str(args[-1]) else '200'
        return ''
    def reload_workers(self):self.calls.append(['workers-reloaded'])

class Workflow(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=P(self.temp.name)
        self.site=self.root/'home/site/public_html';(self.site/'wp-content/themes').mkdir(parents=True);(self.site/'wp-load.php').write_text('<?php')
        self.source=self.root/'source';self.source.mkdir();self.bare=self.root/'remote.git'
        def git(*args,cwd=self.source):subprocess.run(['git']+list(args),cwd=cwd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        self.git=git
        git('init','-q');git('config','user.name','Fixture');git('config','user.email','fixture@example.test')
        for name,data in {'.gitignore':'/vendor/\n/node_modules/\n/assets/dist/\n.env\n','composer.json':'{}','composer.lock':'{}','package.json':'{}','package-lock.json':'{}','functions.php':'<?php'}.items():(self.source/name).write_text(data)
        git('add','.');git('commit','-qm','initial');git('branch','-M','main');git('clone','--bare',str(self.source),str(self.bare));git('remote','add','origin',str(self.bare))
        self.php=self.root/'php';self.php.write_text('fixture');self.php.chmod(0o755)
        a=types.SimpleNamespace(site_id='fixture',web_user='fixture-user',site_root=str(self.site),repo_dir=str(self.site/'wp-content/themes/test-theme'),domain='example.test',repo_url=str(self.bare),branch='main',deploy_key='',config_root=str(self.root/'etc'),settings=None,node_major='22',npm_major='10')
        with patch.object(m.pwd,'getpwnam',return_value=types.SimpleNamespace(pw_uid=65534,pw_gid=65534,pw_dir=str(self.root/'home/site'))):self.p=Fixture(a)
        self.p.state_dir=self.root/'state';self.p.state_dir.mkdir();self.p.log=self.p.state_dir/'log';self.p.log.write_text('')
        self.p.home.mkdir(parents=True);self.p.c={'schema':1,'kind':'wordpress-theme','theme_slug':'test-theme','php_bin':str(self.php),'source_dir':str(self.source),'runtime_env_file':str(self.p.shared/'.env'),'wp_cli':str(self.root/'wp.phar'),'locale':'vi','service_control':False}
    def tearDown(self):self.temp.cleanup()
    def prepare(self):
        with patch.object(m.shutil,'which',return_value='/fixture/composer'):self.p.prepare()
    def test_prepare_builds_privately_and_reuses_verified_artifact(self):
        self.prepare();self.assertFalse(self.p.repo.exists());self.assertEqual(self.p.active,'twentytwentyfive')
        calls=len(self.p.calls);self.prepare();self.assertFalse(any(c[:2]==['npm','ci'] for c in self.p.calls[calls:]));self.assertEqual(self.p.state['phase'],'prepared')
    def test_publish_retains_wordpress_and_private_env(self):
        self.prepare();self.p.publish();self.assertTrue(self.p.repo.is_symlink());self.assertEqual(self.p.active,'test-theme')
        env=self.p.repo/'.env';self.assertEqual(env.resolve(),self.p.shared/'.env');self.assertEqual(env.stat().st_mode&0o777,0o600)
        self.assertIn('CR_EMAILS',env.read_text());self.assertEqual((self.site/'wp-load.php').read_text(),'<?php')
    def test_changed_runtime_artifact_is_rejected(self):
        self.prepare();(P(self.p.state['prepared'])/'assets/dist/app.js').write_text('changed')
        with self.assertRaisesRegex(m.Stop,'artifacts changed'):self.p.publish()
    def test_missing_asset_is_rejected(self):
        self.prepare();(P(self.p.state['prepared'])/'assets/dist/app.js').unlink()
        with self.assertRaises(m.Stop):self.prepare()
    def test_dirty_source_is_not_reset(self):
        (self.source/'functions.php').write_text('user edit')
        with self.assertRaisesRegex(m.Stop,'not clean'):self.prepare()
        self.assertEqual((self.source/'functions.php').read_text(),'user edit')
    def test_publish_failure_restores_previous_code(self):
        self.prepare();self.p.publish();previous=self.p.repo.resolve()
        (self.source/'functions.php').write_text('<?php // second');self.git('add','.');self.git('commit','-qm','second');self.git('push','origin','main')
        self.prepare();self.p.fail_health=True
        with self.assertRaises(m.Stop):self.p.publish()
        self.assertEqual(self.p.repo.resolve(),previous);self.assertEqual(self.p.state['phase'],'publish_failed')
    def test_physical_theme_is_never_silently_replaced(self):
        self.prepare();self.p.repo.mkdir();(self.p.repo/'keep.txt').write_text('existing')
        with self.assertRaisesRegex(m.Stop,'allow_adopt'):self.p.publish()
        self.assertEqual((self.p.repo/'keep.txt').read_text(),'existing')
    def test_runtime_version_mismatch_stops_without_global_changes(self):
        self.p.a.node_major='24'
        with self.assertRaisesRegex(m.Stop,'major'):self.prepare()
        self.assertFalse(self.p.repo.exists())
    def test_relative_traversal_and_shell_hooks_are_rejected(self):
        for bad in ('/tmp/../etc','relative','/path with space'):
            with self.assertRaises(m.Stop):m.safe_path(bad)
        with self.assertRaises(m.Stop):m.settings_valid(dict(self.p.c,hooks=['sudo command']),'test-theme')
    def test_private_rule_preserves_wordpress_block(self):
        marker='# BEGIN WordPress\nexisting rules\n# END WordPress\n';(self.site/'.htaccess').write_text(marker)
        self.p.private_rules();first=(self.site/'.htaccess').read_text();self.assertIn(marker,first);self.p.private_rules();self.assertEqual(first,(self.site/'.htaccess').read_text())
    def test_foreign_remote_is_rejected(self):
        self.p.a.repo_url='git@github.com:foreign/repository.git'
        with self.assertRaisesRegex(m.Stop,'remote'):self.prepare()

class Bootstrap(unittest.TestCase):
    setUp=Workflow.setUp
    tearDown=Workflow.tearDown
    def test_cli_parent_search_in_private_release(self):
        def locate(entry):
            folder=entry.parent.resolve()
            for _ in range(10):
                candidate=folder/'wp-load.php'
                if candidate.is_file(): return candidate
                folder=folder.parent
            return None
        entries=[]
        for module in ('service-control','realtime','push-registration'):
            entry=self.p.releases/'release-fixture/functions/modules'/module/'worker-cli.php'
            entry.parent.mkdir(parents=True,exist_ok=True);entry.write_text('<?php')
            self.assertIsNone(locate(entry));entries.append(entry)
        self.p.ensure_cli_bootstrap()
        for entry in entries:self.assertTrue(locate(entry).samefile(self.site/'wp-load.php'))
        self.p.ensure_cli_bootstrap()
    def test_foreign_bootstrap_alias_is_not_replaced(self):
        self.p.releases.mkdir(parents=True);other=self.root/'other-wp.php';other.write_text('<?php')
        link=self.p.releases/'wp-load.php';link.symlink_to(other)
        with self.assertRaisesRegex(m.Stop,'different WordPress'):self.p.ensure_cli_bootstrap()
        self.assertEqual(link.resolve(),other)
    def test_physical_bootstrap_file_is_retained(self):
        self.p.releases.mkdir(parents=True);link=self.p.releases/'wp-load.php';link.write_text('user-owned file')
        with self.assertRaisesRegex(m.Stop,'non-managed'):self.p.ensure_cli_bootstrap()
        self.assertEqual(link.read_text(),'user-owned file')

class JobStatus(unittest.TestCase):
    setUp=Workflow.setUp
    tearDown=Workflow.tearDown
    def test_active_timer_reports_failed_tick_separately(self):
        import io,contextlib
        self.p.c['service_control']=True
        output=io.StringIO()
        responses=[types.SimpleNamespace(stdout='active\n'),types.SimpleNamespace(stdout='Result=exit-code\nExecMainStatus=1\nExecMainStartTimestamp=recorded\n')]
        with patch.object(m.subprocess,'run',side_effect=responses),contextlib.redirect_stdout(output):self.p.jobs('jobs-status')
        self.assertIn('timer: active',output.getvalue());self.assertIn('[WARN] Last ServiceControl tick: exit-code / exit 1',output.getvalue())

if __name__=='__main__':unittest.main()
