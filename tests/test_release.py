import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('publisher',ROOT/'scripts/publish_images.py')
publisher=importlib.util.module_from_spec(spec);spec.loader.exec_module(publisher)

class ReleaseTests(unittest.TestCase):
    def test_static_compose_and_scripts(self):
        subprocess.run(['python3',str(ROOT/'scripts/validate_release.py')],check=True)

    def test_existing_tag_rejected(self):
        with patch.object(publisher.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'{}','')):
            with self.assertRaisesRegex(RuntimeError,'already exists'):publisher.require_absent('repo:gui-v2')

    def test_network_or_auth_error_is_not_absence(self):
        for error in ['Could not resolve host','unauthorized','denied: requested access','TLS handshake timeout']:
            with self.subTest(error=error),patch.object(publisher.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'',error)):
                with self.assertRaisesRegex(RuntimeError,'Cannot establish'):publisher.require_absent('repo:gui-v2')

    def test_explicit_missing_manifest(self):
        with patch.object(publisher.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','no such manifest: repo:gui-v2')):
            publisher.require_absent('repo:gui-v2')

    def test_old_tag_never_targeted(self):
        data=json.loads((ROOT/'release/images.expected.json').read_text());data['images']['gui']['tag']='shakirulewu/oran-portable:gui-final'
        with patch.object(publisher,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'non-v2'):publisher.preflight(data)
            run.assert_not_called()

    def test_pusher_must_match_gui(self):
        data=json.loads((ROOT/'release/images.expected.json').read_text())
        def run(args):
            if args[1]=='inspect':
                if args[-1]=='oran-portable-gui-pusher':return 'sha256:wrong'
                return data['images']['gui']['local_id']
            return '{}'
        with patch.object(publisher,'run',side_effect=run),patch.object(publisher,'require_absent'):
            with self.assertRaisesRegex(RuntimeError,'identity mismatch'):publisher.preflight(data)

    def test_failed_preflight_prevents_all_writes(self):
        with patch.object(publisher,'preflight',side_effect=RuntimeError('stop')),patch.object(publisher.subprocess,'run') as run:
            with self.assertRaises(RuntimeError):publisher.publish({})
            run.assert_not_called()

    def test_push_receipts_and_shared_gui_reference(self):
        data=json.loads((ROOT/'release/images.expected.json').read_text());digest='sha256:'+'a'*64
        def run(args):return 'Digest: '+digest if args[1]=='buildx' else ''
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'release').mkdir()
            with patch.object(publisher,'ROOT',root),patch.object(publisher,'preflight'),patch.object(publisher,'require_absent'),patch.object(publisher,'run',side_effect=run),patch.object(publisher.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'digest: '+digest,'')):
                publisher.publish(data)
            values=json.loads((root/'release/images.published.json').read_text())
            self.assertEqual(set(values),set(data['images']))
            env=(root/'release/images.published.env').read_text()
            self.assertEqual(env.count('GUI_RELEASE_IMAGE='),1)
            self.assertIn('BRIDGE_RELEASE_IMAGE=shakirulewu/oran-portable:bridge-v2@',env)

    def test_package_excludes_private_data_and_untested_sources(self):
        self.assertFalse((ROOT/'source').exists())
        self.assertFalse((ROOT/'telemetry').exists())
        self.assertFalse((ROOT/'open5gs/subscriber_db.csv').exists())
        self.assertFalse((ROOT/'repairs/topology-clock/app/src').exists())
        self.assertFalse((ROOT/'runtime-config/simulation.env').exists())
        self.assertIn('TESTING RELEASE',(ROOT/'README.md').read_text())

if __name__=='__main__':unittest.main()
