"""Shared pytest fixtures.

Runs Qt headless so UI-touching tests work in CI / over SSH.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
import sys

import pytest


def free_qt_garbage():
    """Free, here on the main thread, the Qt objects the last test left in reference
    cycles: the deletions Qt has queued (deleteLater, and the proxies of lambda slots,
    which hold the lambda and so whatever it captured), then the cycles themselves.

    Left alone, the cycles go whenever Python next collects — on whichever thread is
    allocating then, often a later test's worker thread. A widget freed off the GUI
    thread corrupts the heap on Windows: CI crashed in the collector (12175d6, 12-13)
    after the PaperMeister Sync window tests' windows, threads and workers came
    loose in the sync dialog's test, while its worker ran. Linux doesn't crash."""
    qtcore = sys.modules.get('PyQt6.QtCore')
    if qtcore is None or qtcore.QCoreApplication.instance() is None:
        return
    for _ in range(3):              # freeing one cycle can queue another deletion
        qtcore.QCoreApplication.sendPostedEvents(None, qtcore.QEvent.Type.DeferredDelete.value)
        if not gc.collect():
            break


@pytest.fixture(scope="session")
def qapp():
    """A single QApplication for tests that construct QObjects/QTimers."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
    free_qt_garbage()               # before the interpreter tears it all down in its own order


@pytest.fixture(autouse=True)
def _free_qt_garbage_after_each_test(request):
    yield
    if 'qapp' in request.fixturenames:   # a full collection after all 740 tests costs a third more time
        free_qt_garbage()


@pytest.fixture(autouse=True)
def _keep_papermeister_modules():
    """Some tests re-import `papermeister.*` to re-resolve paths (config
    location, data dir). Left in place, the fresh modules carry a fresh
    peewee proxy, and everything imported earlier — the desktop services —
    still holds the old model classes bound to the old, now uninitialized
    proxy: "Cannot use uninitialized Proxy" in whichever DB-touching UI test
    runs later. Put the original modules back after each test."""
    saved = {k: v for k, v in sys.modules.items() if k.startswith('papermeister')}
    yield
    for name, module in saved.items():
        if sys.modules.get(name) is not module:
            sys.modules[name] = module
    # `from papermeister import x` reads the package attribute. The re-import
    # pointed it at the fresh module — or, when the package itself was
    # re-imported, set it only on the fresh package. Make every submodule
    # in sys.modules reachable as an attribute of its (restored) parent.
    for name in [m for m in sys.modules if m.startswith('papermeister.')]:
        parent, _, child = name.rpartition('.')
        if parent in sys.modules:
            setattr(sys.modules[parent], child, sys.modules[name])
