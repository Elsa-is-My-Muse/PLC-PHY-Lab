"""Guard reporting boundaries: repeated PDUs, missing plugins and invalid profiles."""
import tempfile
import unittest
from pathlib import Path

from tools.analyze_pcap import BASE_FIELDS, OPTIONAL_FIELDS, decode_row, summarize_events
from tools.protocol_report import render_report


def row(**updates):
    fields = {name: "" for name in (*BASE_FIELDS, *OPTIONAL_FIELDS)}
    fields.update({"frame.number": "1", "frame.time_epoch": "1000.0", "frame.time_relative": "0.0", "frame.protocols": "eth:ethertype:homeplug-av"})
    fields.update(updates)
    return fields


class ProtocolReportTests(unittest.TestCase):
    def test_vendor_homeplug_is_not_counted_as_slac(self):
        event = decode_row(row(**{"homeplug_av.mmhdr.mmtype": "0xa001"}))
        summary = summarize_events([event], set(BASE_FIELDS + OPTIONAL_FIELDS))
        self.assertEqual(summary['homeplug_frames'], 1)
        self.assertEqual(summary['slac_frames'], 0)

    def test_missing_v2g_plugin_is_unknown_not_zero(self):
        summary = summarize_events([decode_row(row())], set(BASE_FIELDS))
        self.assertIsNone(summary['v2gtp_frames'])
        self.assertIsNone(summary['v2g_message_name_occurrences'])
        self.assertFalse(summary['rf_decode_performed'])
        self.assertFalse(summary['synchronized_with_rf'])

    def test_multiple_pdus_remain_one_frame(self):
        event = decode_row(row(**{'frame.protocols':'eth:ipv6:tcp:v2gtp', 'v2gtp.protoversion':'0x01|0x01',
            'v2gtp.inverseprotoversion':'0xfe|0xfe','v2gtp.payloadtype':'0x8001|0x8001','v2gtp.length':'4|8',
            'v2gmsg.msgname':'CableCheckReq|CableCheckRes'}))
        summary = summarize_events([event], set(BASE_FIELDS + OPTIONAL_FIELDS))
        self.assertEqual(summary['v2gtp_frames'], 1)
        self.assertEqual(summary['v2gtp_header_occurrences'], 2)
        self.assertEqual(summary['v2g_message_name_occurrences'], 2)
        self.assertTrue(event['v2gtp_header_fields_consistent'])
        self.assertIn('Multiple PDU', event['issues'][0])

    def test_bad_version_and_missing_header_fields_are_flagged(self):
        event = decode_row(row(**{'v2gtp.protoversion':'0x02','v2gtp.inverseprotoversion':'0xfe',
                                  'v2gtp.payloadtype':'0x8001','v2gtp.length':'5'}))
        self.assertFalse(event['v2gtp_header_fields_consistent'])
        event = decode_row(row(**{'v2gtp.payloadtype':'0x8001'}))
        self.assertFalse(event['v2gtp_header_fields_consistent'])

    def test_aag_length_checked_and_not_called_snr(self):
        event = decode_row(row(**{'homeplug_av.mmhdr.mmtype':'0x606e',
            'homeplug_av.gp.cm_atten_char.groups_count':'58','homeplug_av.gp.cm_atten_char.aag':'|'.join(['30']*58)}))
        self.assertTrue(event['attenuation_profile']['single_profile_length_valid'])
        self.assertIn('not SNR',event['attenuation_profile']['meaning'])
        event = decode_row(row(**{'homeplug_av.gp.cm_atten_char.groups_count':'58','homeplug_av.gp.cm_atten_char.aag':'30|31'}))
        self.assertFalse(event['attenuation_profile']['single_profile_length_valid'])

    def test_bad_time_and_broken_table_are_rejected(self):
        for data in (row(**{'frame.time_epoch':'nan'}), {**row(), None:['extra-column']}):
            with self.assertRaises(ValueError):
                decode_row(data)

    def test_nonmonotonic_times_are_reported(self):
        first=decode_row(row())
        second=decode_row(row(**{'frame.number':'2','frame.time_epoch':'999.5'}))
        summary=summarize_events([first,second],set(BASE_FIELDS))
        self.assertFalse(summary['timestamps_monotonic'])
        self.assertEqual(summary['timestamp_span_seconds'],.5)

    def test_html_escapes_names_and_omits_secrets(self):
        event=decode_row(row(**{'v2gmsg.msgname':'<img src=x onerror=alert(1)>','homeplug_av.gp.cm_slac_match.nmk':'secret-key'}))
        report={'captures':[{'source_kind':'synthetic','input_name':'<script>bad()</script>',
                 'input_sha256':'0'*64,'summary':summarize_events([event],set(BASE_FIELDS+OPTIONAL_FIELDS)),'events':[event]}],
                'rf_analysis':None,'tshark':{'missing_optional_fields':[],'version':'test'}}
        text=render_report(report)
        self.assertNotIn('<script>bad()',text)
        self.assertNotIn('<img src=x',text)
        self.assertIn('&lt;img',text)
        self.assertNotIn('secret-key',text)
        self.assertNotIn('http://',text)
        self.assertNotIn('https://',text)


if __name__ == '__main__':
    unittest.main()
