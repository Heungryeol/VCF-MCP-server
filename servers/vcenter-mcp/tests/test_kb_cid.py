"""Issue #24 (3): "Content ID mismatch" is CID/parentCID in the articles, and a
pasted error message is a document question even without a question word."""

from __future__ import annotations

import unittest

from vcenter_mcp.kb import expand_kb_terms, wants_kb


class TestContentId(unittest.TestCase):

    def test_content_id_expands_to_cid(self):
        for q in ("Content ID mismatch 해결 방법", "스냅샷 content id 불일치", "ContentID mismatch", "콘텐츠 ID 불일치"):
            self.assertIn("cid", expand_kb_terms(q), q)
            self.assertIn("parentcid", expand_kb_terms(q), q)
        self.assertNotIn("cid", expand_kb_terms("content library 만드는 방법"))

    def test_a_pasted_error_message_is_a_document_question(self):
        for q in ("The content ID of the parent virtual disk does not match the corresponding parent content ID in the child",
                  "The parent virtual disk has been modified since the child was created",
                  "Failed to lock the file", "Unable to access file since it is locked",
                  "An error occurred while consolidating disks: Could not open/create change tracking file"):
            self.assertTrue(wants_kb(q), q)
        for q in ("데이터스토어 여유 공간 보여줘", "VM 목록 보여줘", "esx08 디스크 보여줘", "bvx-mcp 통합 필요해?"):
            self.assertFalse(wants_kb(q), q)


if __name__ == "__main__":
    unittest.main()
