"""Fleet -> Discovered: a row's addresses (IPv4 and IPv6, compressed, each once) and the search for one"""
import discovered


def test_a_whole_address_is_searched_compressed_and_case_insensitive():
    assert discovered.search_values("2001:DB8:0:0:0:0:0:1") == {"search": "2001:db8::1", "search_mac": "", "search_ip": "2001:db8::1"}
    assert discovered.search_values(" 10.0.0.21 ")["search_ip"] == "10.0.0.21"
    long = "2001:db8:1234:5678:9abc:def0:1234:5678"
    assert discovered.search_values(long.upper())["search"] == long


def test_a_part_of_an_ipv6_address_is_text_not_a_mac():
    assert discovered.search_values("2001:db8:12") == {"search": "2001:db8:12", "search_mac": "", "search_ip": ""}
    assert discovered.search_values("fe80::1:")["search_mac"] == ""
    assert discovered.search_values("02:a7")["search_mac"] == "02a7"
    assert discovered.search_values("02a7000000f1")["search_mac"] == "02a7000000f1"
    # a MAC in any notation still is one
    assert discovered.search_values("02-A7-00-00-00-F1")["search_mac"] == "02a7000000f1"
    assert discovered.search_values("pc-0101") == {"search": "pc-0101", "search_mac": "", "search_ip": ""}
    assert discovered.search_values(None)["search_ip"] == ""


def test_every_address_of_a_row_once_its_own_first():
    out = {"ip": "10.0.0.25", "clusterHosts": [{"ip": "10.0.0.25", "node": None}, {"ip": "2001:DB8::25", "node": None}],
           "alsoAt": ["10.0.0.63"]}
    linked = [{"ip": "10.0.0.63"}, {"ip": "2001:0db8:0000:0000:0000:0000:0000:0026"}, {"ip": None}]
    assert discovered.addresses_of(out, linked) == ["10.0.0.25", "2001:db8::25", "10.0.0.63", "2001:db8::26"]
    assert discovered.addresses_of({"ip": None}, []) == []


def test_the_csv_lists_every_address():
    row = {"addresses": ["10.0.0.21", "2001:db8:1234:5678:9abc:def0:1234:5678"], "ip": "10.0.0.21"}
    cells = dict(zip(discovered.EXPORT_COLUMNS, discovered.export_cells(row)))
    assert cells["addresses"] == "10.0.0.21 2001:db8:1234:5678:9abc:def0:1234:5678"
    assert cells["ip"] == "10.0.0.21"
