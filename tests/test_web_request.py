import os

import requests

from jal.net.web_request import EXTRA_ROOTS, ExtraRootAdapter

ROOT_CN = 'Russian Trusted Root CA'


def _roots(adapter) -> list:
    return [dict(x[0] for x in cert['subject']).get('commonName') for cert in adapter._context.get_ca_certs()]


# The shipped root is trusted for MOEX only; every other host keeps the standard bundle
def test_extra_root_is_scoped_to_its_host():
    session = requests.Session()
    for prefix, root_file in EXTRA_ROOTS.items():
        session.mount(prefix, ExtraRootAdapter(root_file))
    moex = session.get_adapter("https://iss.moex.com/iss/securities.json")
    assert isinstance(moex, ExtraRootAdapter)
    assert ROOT_CN in _roots(moex)
    assert len(_roots(moex)) > 1                         # the standard bundle is kept alongside it
    assert not isinstance(session.get_adapter("https://www.cbr.ru/scripts/XML_daily.asp"), ExtraRootAdapter)
    assert not isinstance(session.get_adapter("https://iss.moex.com.example.org/"), ExtraRootAdapter)
