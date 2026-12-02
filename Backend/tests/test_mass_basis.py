"""Composition on a mass basis (`ws`): converted to mole fractions once, results identical to the equivalent `zs`."""
import pytest
from fastapi.testclient import TestClient

from app.schemas import CPCalcInput
from app.thermo_service import identify
from main import app

client = TestClient(app, raise_server_exceptions=False)

WATER, HEXANE, METHANE, ETHANE, ETHYLENE = "7732-18-5", "110-54-3", "74-82-8", "74-84-0", "74-85-1"
MW = {WATER: 18.01528, HEXANE: 86.17536, METHANE: 16.04246, ETHANE: 30.06904, ETHYLENE: 28.05316}


def to_mole(comps, ws):
    n = [w / MW[c] for c, w in zip(comps, ws)]
    return [x / sum(n) for x in n]


STATE = {"T": 300, "P": 101325}
CONDITIONS = {"T_in": 300, "P_in": 101325, "T_out": 380, "P_out": 101325}
CURVE = {"P": 101325, "T_start": 300, "T_end": 340, "interval": 20}
CASES = {
    "/cp_calc": STATE, "/density_calc": STATE, "/mw_calc": STATE, "/vf_calc": STATE,
    "/triphase_cp_calc": STATE, "/triphase_mw_calc": STATE, "/triphase_vf_calc": STATE,
    "/eos_stream_calc": STATE, "/eos_enthalpy_calc": CONDITIONS, "/eos_cp_curve_calc": CURVE,
}


def same(a, b, path=""):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for k in a:
            same(a[k], b[k], f"{path}.{k}")
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{path}[{i}]")
    elif isinstance(a, float):
        assert a == pytest.approx(b, rel=1e-9, abs=1e-12), (path, a, b)
    else:
        assert a == b, (path, a, b)


@pytest.mark.parametrize("path", list(CASES))
def test_mass_fractions_give_the_same_result_as_the_equivalent_mole_fractions(path):
    comps, ws = [WATER, HEXANE], [0.2, 0.8]
    zs = [w / identify(c).mw for c, w in zip(comps, ws)]
    zs = [z / sum(zs) for z in zs]
    by_mass = client.post(path, json={**CASES[path], "components": comps, "ws": ws})
    by_mole = client.post(path, json={**CASES[path], "components": comps, "zs": zs})
    assert by_mass.status_code == 200 and by_mole.status_code == 200, (by_mass.text, by_mole.text)
    same(by_mass.json()["data"], by_mole.json()["data"])
    assert by_mass.json()["units"] == by_mole.json()["units"]
    assert by_mass.json()["meta"]["basis"] == "mass" and by_mole.json()["meta"]["basis"] == "mole"


def test_conversion_matches_an_independent_hand_calculation():
    req = CPCalcInput(components=[WATER, HEXANE], ws=[0.2, 0.8])
    expected = to_mole([WATER, HEXANE], [0.2, 0.8])  # 0.2/18.015 = 0.0111, 0.8/86.175 = 0.00928 -> 0.5446 / 0.4554
    assert expected[0] == pytest.approx(0.5446, abs=5e-4)
    assert list(req.normalized_zs()) == pytest.approx(expected, rel=1e-5)


def test_equal_masses_are_not_equal_moles():
    z = CPCalcInput(components=[WATER, HEXANE], ws=[0.5, 0.5]).normalized_zs()
    assert z[0] > 0.8 and z[0] + z[1] == pytest.approx(1.0)  # water is light: 50 mass % is about 83 mole %


def test_pure_component_is_the_same_on_either_basis():
    a = client.post("/eos_stream_calc", json={**STATE, "components": [METHANE], "ws": [1]}).json()["data"]
    b = client.post("/eos_stream_calc", json={**STATE, "components": [METHANE], "zs": [1]}).json()["data"]
    same(a, b)


def test_mass_fractions_that_do_not_add_up_to_one_are_rescaled_and_flagged():
    r = client.post("/cp_calc", json={**STATE, "components": [WATER, HEXANE], "ws": [20, 80]}).json()  # 20 and 80 mass units
    ref = client.post("/cp_calc", json={**STATE, "components": [WATER, HEXANE], "ws": [0.2, 0.8]}).json()
    assert r["meta"]["zs_normalized"] is True and ref["meta"]["zs_normalized"] is False
    same(r["data"], ref["data"])


def test_zero_mass_fraction_component_is_skipped():
    a = client.post("/eos_stream_calc", json={**STATE, "components": [WATER, HEXANE, METHANE], "ws": [0.2, 0.8, 0]}).json()
    b = client.post("/eos_stream_calc", json={**STATE, "components": [WATER, HEXANE], "ws": [0.2, 0.8]}).json()
    assert a["data"]["n_components_used"] == 2
    same(a["data"], b["data"])


def test_enthalpy_mass_basis_with_the_c2_override_pair():
    body = {**CONDITIONS, "components": [ETHYLENE, ETHANE], "ws": [0.6, 0.4]}
    zs = to_mole([ETHYLENE, ETHANE], [0.6, 0.4])
    a = client.post("/eos_enthalpy_calc", json=body).json()["data"]
    b = client.post("/eos_enthalpy_calc", json={**CONDITIONS, "components": [ETHYLENE, ETHANE], "zs": zs}).json()["data"]
    assert a["ethylene_ethane_kij_override"] is True
    assert a["duty"]["sp_duty"] == pytest.approx(b["duty"]["sp_duty"], rel=1e-4)


# ------------------------------------------------------------------------- validation
def msg(r):
    return str(r.json()["error"]["details"])


def test_both_zs_and_ws_is_rejected():
    r = client.post("/cp_calc", json={**STATE, "components": [WATER, HEXANE], "zs": [0.5, 0.5], "ws": [0.5, 0.5]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error" and "not both" in msg(r)


@pytest.mark.parametrize("ws,text", [
    ([0.5], "components (2) and ws (1) must have the same length"),
    ([0.5, -0.1], "mass fractions cannot be negative"),
    ([0, 0], "sum of mass fractions must be greater than zero"),
    ([0.5, "x"], None),
    ([], None),
])
def test_bad_mass_fractions_are_rejected(ws, text):
    r = client.post("/cp_calc", json={**STATE, "components": [WATER, HEXANE], "ws": ws})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    if text:
        assert text in msg(r)


def test_non_finite_mass_fraction_is_rejected():
    r = client.post("/cp_calc", content=b'{"T":300,"P":101325,"components":["7732-18-5","110-54-3"],"ws":[1e999,0.5]}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422


def test_unknown_cas_on_a_mass_basis_is_unknown_component():
    r = client.post("/cp_calc", json={**STATE, "components": [WATER, "9999-99-9"], "ws": [0.5, 0.5]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_component"


def test_names_are_still_rejected_on_a_mass_basis():
    r = client.post("/cp_calc", json={**STATE, "components": ["water", HEXANE], "ws": [0.5, 0.5]})
    assert r.status_code == 422 and "CAS" in msg(r)


def test_mole_basis_requests_are_unchanged_and_default_basis_is_mole():
    r = client.post("/cp_calc", json={**STATE, "components": [WATER, HEXANE], "zs": [0.5, 0.5]}).json()
    assert r["status"] == "success" and r["meta"]["basis"] == "mole"
    assert client.post("/cp_calc", json=STATE).json()["meta"]["basis"] == "mole"  # defaults still work


def test_vent_api_has_no_composition_and_no_basis():
    r = client.post("/vent_flow_calc", json={"opening_values": [10, 20, 30], "flow_values": [1, 2, 3.5], "degree": 1}).json()
    assert "basis" not in r["meta"]


# ------------------------------------------------------------------------- documentation
SPEC = client.get("/openapi.json").json()


@pytest.mark.parametrize("path", list(CASES))
def test_every_composition_endpoint_documents_ws(path):
    schema = SPEC["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    props = SPEC["components"]["schemas"][schema["$ref"].split("/")[-1]]["properties"]
    assert "ws" in props and "zs" in props and "mass fraction" in props["ws"]["description"].lower()
    assert "mass fractions" in SPEC["paths"][path]["post"]["description"]


def test_vent_api_documentation_does_not_mention_mass_fractions():
    assert "mass fractions" not in SPEC["paths"]["/vent_flow_calc"]["post"]["description"]


def test_mixture_molecular_weight_is_the_mass_basis_harmonic_mean():
    """For mass fractions w, the mixture MW must be 1 / sum(w_i / MW_i): an independent check of the conversion."""
    comps, ws = [WATER, HEXANE, METHANE], [0.1, 0.7, 0.2]
    expected = 1 / sum(w / MW[c] for c, w in zip(comps, ws))
    d = client.post("/eos_stream_calc", json={"T": 300, "P": 101325, "components": comps, "ws": ws}).json()["data"]
    assert d["mixture"]["MW"] == pytest.approx(expected, rel=1e-5)
    m = client.post("/mw_calc", json={"T": 300, "P": 101325, "components": comps, "ws": ws}).json()["data"]
    assert m["MW_avg"] == pytest.approx(expected, rel=1e-5)


# ------------------------------------------------------------------------- the explicit `basis` key
PAIR = {"components": [WATER, HEXANE]}


def test_basis_mass_with_ws_and_basis_mole_with_zs_are_accepted():
    m = client.post("/cp_calc", json={**STATE, **PAIR, "basis": "mass", "ws": [0.2, 0.8]}).json()
    z = client.post("/cp_calc", json={**STATE, **PAIR, "basis": "mole", "zs": [0.5, 0.5]}).json()
    assert m["status"] == "success" and m["meta"]["basis"] == "mass"
    assert z["status"] == "success" and z["meta"]["basis"] == "mole"
    inferred = client.post("/cp_calc", json={**STATE, **PAIR, "ws": [0.2, 0.8]}).json()
    same(m["data"], inferred["data"])  # basis is optional and inferred from the array


@pytest.mark.parametrize("body,text", [
    ({"basis": "mass", "zs": [0.5, 0.5]}, "basis is 'mass': send the mass fractions in ws (zs holds mole fractions)"),
    ({"basis": "mass"}, "basis is 'mass': send the mass fractions in ws"),
    ({"basis": "mole", "ws": [0.2, 0.8]}, "basis is 'mole' but the fractions were sent in ws"),
    ({"basis": "mass", "zs": [0.5, 0.5], "ws": [0.2, 0.8]}, "not both"),
])
def test_basis_that_does_not_match_the_array_is_rejected(body, text):
    r = client.post("/cp_calc", json={**STATE, **PAIR, **body})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert text in str(r.json()["error"]["details"])


@pytest.mark.parametrize("bad", ["weight", "molar", "percent", "", 1, True, ["mass"]])
def test_unknown_basis_values_are_rejected(bad):
    r = client.post("/cp_calc", json={**STATE, **PAIR, "basis": bad, "zs": [0.5, 0.5]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert r.json()["error"]["details"][0]["field"] == "basis"


def test_basis_is_case_and_space_insensitive():
    r = client.post("/cp_calc", json={**STATE, **PAIR, "basis": " Mass ", "ws": [0.2, 0.8]})
    assert r.status_code == 200 and r.json()["meta"]["basis"] == "mass"


def test_null_basis_means_not_given():
    assert client.post("/cp_calc", json={**STATE, **PAIR, "basis": None, "zs": [0.5, 0.5]}).status_code == 200


def test_basis_mole_alone_uses_the_default_zs():
    assert client.post("/cp_calc", json={**STATE, "basis": "mole"}).json()["meta"]["basis"] == "mole"


@pytest.mark.parametrize("path", list(CASES))
def test_basis_is_accepted_on_every_endpoint(path):
    r = client.post(path, json={**CASES[path], **PAIR, "basis": "mass", "ws": [0.2, 0.8]})
    assert r.status_code == 200 and r.json()["meta"]["basis"] == "mass"


def test_the_pasted_enthalpy_request_works():
    body = {"components": [WATER], "ws": [1], "basis": "mass", "T_in": 300, "P_in": 101325, "T_out": 400, "P_out": 101325}
    r = client.post("/eos_enthalpy_calc", json=body)
    assert r.status_code == 200 and r.json()["data"]["duty"]["sp_duty"] == pytest.approx(2717.545, rel=1e-4)


@pytest.mark.parametrize("path", list(CASES))
def test_basis_is_documented_on_every_composition_endpoint(path):
    schema = SPEC["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]
    props = SPEC["components"]["schemas"][schema["$ref"].split("/")[-1]]["properties"]
    assert "basis" in props and "'mass'" in props["basis"]["description"]
    assert "`basis`" in SPEC["paths"][path]["post"]["description"]
