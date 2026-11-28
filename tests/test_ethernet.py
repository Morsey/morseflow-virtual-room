from pathlib import Path

import ethernet


def test_the_shim_is_the_module_imported():
    assert Path(ethernet.__file__).parent.name == "shims"


def test_always_ready_with_a_fake_address():
    service = ethernet.EthernetService()
    assert service.update(0) is True
    assert service.is_ready() is True
    assert service.ip_address() == "127.0.0.1"
