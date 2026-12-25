import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from video_encoder_ui import dvd_menu
from video_encoder_ui.dvd_import import new_project


class DvdMenuOwnershipTest(unittest.TestCase):
    def test_menu_catalogue_keeps_the_exact_edition_for_identified_episodes(self):
        data = {'series_title': 'Code Quantum', 'dvd_edition_id': 18, 'ean': '5050582454376',
                'episodes': [{'record_id': 15124, 'season': 2, 'episode': 8,
                              'french_title': 'Jimmy', 'original_title': 'Jimmy'}]}
        with patch.object(dvd_menu, 'menu_buttons', return_value={1: [(1, 4, 'Jimmy')]}), \
                patch.object(dvd_menu, 'capture', return_value=[]), \
                patch.object(dvd_menu, 'menu_matches', return_value={4: {15124}}):
            result = dvd_menu.proposals('/dev/sr0', data)
        self.assertEqual(18, result['dvd_edition_id'])
        self.assertEqual('5050582454376', result['ean'])
        self.assertEqual(15124, result['episodes'][0]['record_id'])

    def test_resumed_copy_keeps_its_edition_in_the_saved_project(self):
        copied = {'path': '/commun/to_be_cut/DVD/title.mkv', 'dvd_title': 4,
                  'signature': {'size': 100, 'mtime_ns': 123}, 'duration': 2700,
                  'menu_episode': {'record_id': 15124, 'dvd_edition_id': 18, 'ean': '5050582454376'}}
        document = new_project(copied, [{'index': 1, 'role': 'french'}], [])
        self.assertEqual(18, document['dvd']['edition_id'])
        self.assertEqual('5050582454376', document['dvd']['ean'])
        self.assertEqual(copied['signature'], document['dvd']['signature'])

    def test_binding_sends_the_stored_edition_even_after_a_project_was_reopened(self):
        document = {'project_id': 'project', 'sources': [], 'dvd': {'edition_id': 18, 'ean': '5050582454376'}}
        link = Mock()
        link.configuration.return_value = {'url': 'https://vidb.test', 'token': 'token'}
        link.source_paths.return_value = ['/commun/to_be_cut/DVD/title.mkv']
        link.checked_response.return_value = {'status': 'identified', 'record_id': 15124}
        with patch.object(dvd_menu, 'VidbProjectLink', return_value=link), \
                patch.object(dvd_menu, 'request_json', return_value={}) as request:
            dvd_menu.bind_episode(document, Path('/videos/Jimmy.json'), 15124)
        payload = request.call_args.args[1]
        self.assertEqual(18, payload['dvd_edition_id'])
        self.assertEqual(15124, payload['record_id'])
        self.assertEqual(['/commun/to_be_cut/DVD/title.mkv'], payload['project']['source_paths'])

    def test_old_projects_without_an_edition_remain_usable_without_guessing_an_ean(self):
        link = Mock()
        link.checked_response.return_value = {'status': 'identified', 'record_id': 15124}
        with patch.object(dvd_menu, 'VidbProjectLink', return_value=link), \
                patch.object(dvd_menu, 'request_json', return_value={}) as request:
            dvd_menu.bind_episode({'project_id': 'old', 'sources': [], 'dvd': {}},
                                  Path('/videos/Jimmy.json'), 15124)
        self.assertNotIn('dvd_edition_id', request.call_args.args[1])


if __name__ == '__main__':
    unittest.main()
