"""Local review UI: confirm authorship, order versions and view files (ADR-0007).

It runs on 127.0.0.1 only and shows content from old archives, which is treated as untrusted:
everything is escaped, and scripts come from this package only.

This module puts the pieces together: the pages and actions are mixins in `review_*.py`, the HTTP side with its
checks is `review_server`, and the routes below say which method answers which address.
"""

import threading
from html import escape as e
from http.server import ThreadingHTTPServer
from pathlib import Path

from .config import Config
from .db import CLASSIFY_NEEDED, connect, needs_classify
from .review_ai import AiPages
from .review_blob import BlobPages
from .review_browse import BrowsePages
from .review_decisions import DecisionPages
from .review_encoding import EncodingPages
from .review_explain import ExplainPages
from .review_lineage import LineagePages
from .review_names import NamePages
from .review_packages import PackagePages
from .review_projects import ProjectPages
from .review_queries import unit_usage
from .review_relations import RelationPages
from .review_rules import RulePages
from .review_server import HOST, make_handler
from .review_tidy import TidyPages
from .review_tidy_libraries import TidyLibraryPages
from .review_tidy_packages import TidyPackagePages
from .review_tidy_publishers import TidyPublisherPages
from .scan import blob_path
from .webbase import valid_hash

# Address -> the method of `App` that answers it. A page answers GET and shows HTML, an action answers POST,
# changes the catalog and returns where to go next.
PAGES = {
    "/": "page_queue", "/family": "page_family", "/blob": "page_blob", "/preview": "page_preview",
    "/diff": "page_diff", "/diff-preview": "page_diff_preview", "/browse": "page_browse", "/damaged": "page_damaged", "/decide-check": "page_decide_check",
    "/encoding": "page_encoding", "/names": "page_names", "/ai": "page_ai", "/packages": "page_packages",
    "/tidy": "page_tidy", "/tidy-publishers": "page_tidy_publishers", "/tidy-libraries": "page_tidy_libraries",
    "/tidy-library": "page_tidy_library", "/tidy-packages": "page_tidy_packages",
    "/tidy-package": "page_tidy_package", "/tidy-rule": "page_tidy_rule", "/package": "page_package", "/unproven": "page_unproven",
    "/rules": "page_rules", "/rule": "page_rule", "/rule-new": "page_rule_new", "/relations": "page_relations",
}
ACTIONS = {
    "/tidy-pkg-rename": "action_tidy_pkg_rename", "/tidy-pkg-name-reset": "action_tidy_pkg_name_reset",
    "/tidy-pkg-publisher": "action_tidy_pkg_publisher",
    "/tidy-pkg-publisher-reset": "action_tidy_pkg_publisher_reset", "/tidy-lib-rename": "action_tidy_lib_rename",
    "/tidy-lib-name-reset": "action_tidy_lib_name_reset", "/tidy-pub-add": "action_tidy_pub_add",
    "/tidy-pub-remove": "action_tidy_pub_remove", "/tidy-lib-confirm": "action_tidy_lib_confirm",
    "/tidy-lib-reject": "action_tidy_lib_reject", "/tidy-lib-restore": "action_tidy_lib_restore",
    "/tidy-lib-undo": "action_tidy_lib_undo", "/tidy-pkg-confirm": "action_tidy_pkg_confirm",
    "/tidy-pkg-reject": "action_tidy_pkg_reject", "/tidy-pkg-restore": "action_tidy_pkg_restore",
    "/tidy-pkg-undo": "action_tidy_pkg_undo", "/tidy-confirm": "action_tidy_confirm",
    "/tidy-reject": "action_tidy_reject", "/tidy-restore": "action_tidy_restore", "/tidy-undo": "action_tidy_undo",
    "/package-confirm": "action_package_confirm", "/package-reject": "action_package_reject",
    "/package-restore": "action_package_restore", "/ai-ask": "action_ai_ask", "/ai-accept": "action_ai_accept",
    "/ai-dismiss": "action_ai_dismiss", "/decide": "action_decide", "/date": "action_date", "/split": "action_split",
    "/merge": "action_merge", "/project": "action_project", "/annotate": "action_annotate", "/unannotate": "action_unannotate",
    "/names-set": "action_names_set", "/names-reset": "action_names_reset", "/encoding-set": "action_encoding_set",
    "/encoding-reset": "action_encoding_reset", "/unannotate-detached": "action_unannotate_detached",
    "/rule-create": "action_rule_create", "/rule-confirm": "action_rule_confirm",
    "/rule-reject": "action_rule_reject", "/rule-restore": "action_rule_restore",
    "/rule-delete": "action_rule_delete", "/relate": "action_relate", "/relate-clear": "action_relate_clear",
    "/ai-explain": "action_ai_explain", "/ai-explain-dismiss": "action_ai_explain_dismiss",
}


class App(
    LineagePages, BlobPages, BrowsePages, DecisionPages, RulePages, AiPages, PackagePages,
    TidyPages, TidyPackagePages, TidyLibraryPages, TidyPublisherPages, EncodingPages, NamePages, ProjectPages,
    RelationPages, ExplainPages,
):
    def __init__(self, workspace: Path, config: Config):
        self.workspace = workspace
        self.config = config
        self.sensitive = config.sensitive_regexes()
        self.write_lock = threading.Lock()
        conn = connect(workspace)
        try:
            self.usage = unit_usage(conn)
            self.outdated = needs_classify(conn)  # the server looks again before each page
        finally:
            conn.close()

    def pages(self) -> dict:
        return {path: getattr(self, name) for path, name in PAGES.items()}

    def actions(self) -> dict:
        return {path: getattr(self, name) for path, name in ACTIONS.items()}

    def is_sensitive(self, path: str) -> bool:
        return any(regex.search(path) for regex in self.sensitive)

    def read_blob(self, digest: str) -> bytes:
        return blob_path(self.workspace, digest).read_bytes()

    _hash = staticmethod(valid_hash)

    def layout(self, title: str, body: str) -> str:
        notice = f'<div class="flash">{e(CLASSIFY_NEEDED).replace("`kurator classify`", "<code>kurator classify</code>")}</div>'
        return (
            '<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{e(title)} · Kurator</title><link rel="stylesheet" href="/static/app.css">'
            '<script src="/static/app.js" defer></script></head><body>'
            '<header class="top"><strong>Kurator</strong><nav><a href="/">Review</a>'
            '<a href="/relations">Related</a><a href="/browse">Files</a><a href="/rules">Rules</a><a href="/ai">AI</a><a href="/packages">Packages</a><a href="/tidy">Tidy</a><a href="/damaged">Damaged</a></nav></header>'
            f'<main>{notice if self.outdated else ""}{body}</main></body></html>'
        )


def create_server(workspace: Path, config: Config, port: int) -> ThreadingHTTPServer:
    holder = [port]
    server = ThreadingHTTPServer((HOST, port), make_handler(App(workspace, config), holder))
    server.daemon_threads = True
    holder[0] = server.server_address[1]
    return server
