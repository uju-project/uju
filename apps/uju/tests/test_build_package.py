"""`uju.build` 의 판정들을 확인합니다. 여러 명령이 같은 함수를 쓰므로 답도 같아야 합니다."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from uju import config as uju_config
from uju.build import builder
from uju.build import cache as buildcache
from uju.build import target as buildtarget
from uju.cli import _bake
from uju.cli.main import main as uju_main

MODEL_SOURCE = '''\
"""상품 하나를 선언한 모델입니다. `[build] products` 로 고릅니다."""
from enum import StrEnum

from uju import ModelSpec, Uju


class Product(StrEnum):
    X = "X"


class Model(Uju):
    uju_spec = ModelSpec(products=Product)

    def out(self, t: int) -> float:
        return float(t)
'''


# =============================================================================
# uju 소스의 지문
# =============================================================================
def test_the_uju_source_digest_covers_the_whole_package() -> None:
    """지문은 `uju` 패키지의 모든 소스로 계산합니다.

    지문을 계산하는 모듈이 있는 `uju/build/` 만으로 계산하지 않습니다.
    """
    import uju

    root = Path(uju.__file__).resolve().parent
    assert Path(buildcache.__file__).resolve().parent == root / "build"
    names = {name for name, _path in buildcache.uju_source_files()}
    assert {"__init__.py", "fileformat.py", "build/cache.py", "build/layout.py", "cli/__init__.py"} <= names
    assert any(name.startswith("compiler/") for name in names)
    expected = buildcache.files_digest(buildcache.uju_source_files())
    assert buildcache.uju_source_digest() == expected


def test_the_uju_source_digest_leaves_out_files_the_wheel_does_not_ship(tmp_path, monkeypatch) -> None:
    """배포하지 않는 `AGENTS.md` 는 지문에 넣지 않습니다. 편집 가능 설치와 wheel 의 지문이 같아야 합니다."""
    package = tmp_path / "uju"
    (package / "build").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "build" / "cache.py").write_text("x = 1\n", encoding="utf-8")
    (package / "build" / "AGENTS.md").write_text("# 규칙\n", encoding="utf-8")
    (package / "README.md").write_text("# 실리는 문서\n", encoding="utf-8")
    monkeypatch.setattr(buildcache, "uju_package_dir", lambda: package)

    names = [name for name, _path in buildcache.uju_source_files()]

    assert names == ["README.md", "__init__.py", "build/cache.py"]


def test_no_uju_source_file_is_excluded_from_the_wheel() -> None:
    """지문을 계산하는 파일 가운데 `pyproject.toml` 의 wheel 제외 규칙에 맞는 것이 없습니다.

    제외 규칙에 이름을 더하면 `build.cache.UNSHIPPED_FILENAMES` 에도 더해야 합니다.
    """
    import fnmatch
    from pathlib import Path

    import tomllib

    import uju

    package_dir = Path(uju.__file__).resolve().parent
    pyproject = package_dir.parent.parent / "pyproject.toml"
    if not pyproject.is_file():
        pytest.skip("저장소 체크아웃이 아닙니다(wheel 설치)")
    wheel = tomllib.loads(pyproject.read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]["wheel"]
    patterns = [pattern.lstrip("/") for pattern in wheel.get("exclude", [])]
    patterns += [pattern[1:].lstrip("/") for pattern in wheel.get("artifacts", []) if pattern.startswith("!")]
    assert patterns, "wheel 제외 규칙을 찾지 못했습니다"

    excluded = sorted(
        name
        for name, _path in buildcache.uju_source_files()
        if any(fnmatch.fnmatchcase(f"src/uju/{name}", pattern) for pattern in patterns)
    )

    assert excluded == [], f"wheel 에서 빠지는 파일이 uju 소스 지문에 들어갑니다: {excluded}"


# =============================================================================
# 빌드할 상품
# =============================================================================
@pytest.fixture()
def app(tmp_path):
    """빌드할 상품을 적은 작업 폴더입니다. 바로 아래에 모델 패키지가 있습니다."""
    root = tmp_path / "app"
    package = root / "knobmodel"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(MODEL_SOURCE, encoding="utf-8")
    (root / "uju.toml").write_text(
        '[build]\ndir = "build"\nproducts = ["x"]\n\n[[run.vars]]\nname = "out"\ntime = 0\n',
        encoding="utf-8",
    )
    uju_config.set_app_root(root)
    return root


def test_the_given_products_win_over_the_configured_ones(app) -> None:
    assert buildtarget.resolve_products() == ("x",)
    assert buildtarget.resolve_products(["C ", "d"]) == ("c", "d")
    # 빈 목록은 주지 않은 것입니다. `--products ""` 는 설정의 상품을 씁니다.
    assert buildtarget.resolve_products([]) == ("x",)


def test_the_build_the_fingerprint_and_the_bake_resolve_the_same_products(app, monkeypatch) -> None:
    """`uju build`, 캐시의 지문, 하위 빌드가 같은 상품을 고릅니다."""
    seen: list[tuple] = []

    def fake_run(module, model_cls, build_dir, **kwargs):
        seen.append(tuple(kwargs["products"]))

    monkeypatch.setattr(builder, "run", fake_run)

    # `uju build` 는 설정의 값을 씁니다.
    assert uju_main(["-C", str(app), "build"]) == 0
    # 캐시의 지문은 호출자의 설정으로 계산합니다.
    key = buildtarget.build_key(app, [("out", 0)])
    fingerprint = key.products
    # 하위 빌드는 설정을 읽지 않고 지문의 값을 씁니다.
    _bake.bake(buildtarget.bake_document(app, app / "staging", key))

    assert seen[0] == fingerprint == seen[1] == ("x",)


def test_products_that_differ_only_in_case_are_the_same_build_key(app) -> None:
    """`[build] products` 의 대소문자만 다르면 같은 지문입니다.

    빌드는 상품 이름의 대소문자를 구별하지 않습니다. 상품의 순서가 다르면 `main.py` 의 `BUILD_PRODUCTS` 도 다르므로 다른
    빌드입니다.
    """
    config_file = app / "uju.toml"

    def key_for(products: str) -> buildcache.BuildKey:
        config_file.write_text(
            f'[build]\nproducts = {products}\n\n[[run.vars]]\nname = "out"\ntime = 0\n', encoding="utf-8"
        )
        uju_config.reload()
        return buildtarget.build_key(app, ["out"])

    lower = key_for('["term", "ul"]')
    assert lower.products == ("term", "ul")
    assert key_for('["TERM", " Ul "]').fingerprint() == lower.fingerprint()
    assert key_for('["ul", "term"]').fingerprint() != lower.fingerprint()


# =============================================================================
# 생성한 `main.py` 읽기
# =============================================================================
def _stub_build(folder):
    """생성한 `main.py` 처럼 상수가 있는 빌드 폴더를 만듭니다.

    이 파일을 import 하면 예외가 납니다. 완료 마커도 있습니다.
    """
    from uju import __version__ as uju_version
    from uju.build import marker

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "main.py").write_text(
        "import sys\n\n"
        'sys.exit("import 하면 안 됩니다")\n\n'
        f"BUILD_INFO = {{'uju_version': {uju_version!r}, 'uju_source': {buildcache.uju_source_digest()!r}, "
        "'model_version': '1', 'model_digest': 'm'}\n"
        "BUILD_DIGEST = 'b'\n"
        "OUTPUT_NAMES = ['out']\n"
        "TIME_AXIS = 12\n"
        "AXES_DEFAULTS = {'NB': 2}\n"
        "PARAMS_DEFAULTS = {'RATE': 0.5}\n"
        "POLICY_FIELDS = {'reads': {'': {'SEED': ('SEED',)}}, 'optional': (), 'prefixes': {}, "
        "'unknown': (), 'kinds': {}}\n"
        "TABLE_READS = {}\n"
        "ENGINE_STATE = {'fixed': 16, 'per_step': 24}\n",
        encoding="utf-8",
    )
    marker.write(folder, {"package": "stub"})
    return folder


def test_one_command_parses_the_runner_once(tmp_path, run_job, monkeypatch) -> None:
    """명령 하나가 `main.py` 를 여러 번 읽어도 파싱은 한 번만 합니다. 큰 모델에서는 파싱에도 시간이 듭니다."""
    import pandas as pd

    from uju.build import layout
    from uju.cli import gate, run_cmd
    from uju.run import preflight

    build = _stub_build(tmp_path / "build")
    policies = tmp_path / "policies"
    policies.mkdir()
    pd.DataFrame({"SEED": [1.0]}).to_parquet(policies / "P.parquet", index=False)
    job = run_job(num_scenarios=3, policy_dir=str(policies), axes={"NB": 2})

    # `BUILD_DIGEST` 가 있는 텍스트는 `main.py` 뿐입니다.
    import ast

    parsed: list[int] = []
    original = ast.parse

    def counting_parse(source, *args, **kwargs):
        text = source.decode("utf-8") if isinstance(source, bytes) else str(source)
        if "BUILD_DIGEST" in text:
            parsed.append(len(text))
        return original(source, *args, **kwargs)

    monkeypatch.setattr(ast, "parse", counting_parse)

    run_cmd.runner_script(build)
    facts = layout.BuildFacts.of(build)
    gate.gate(job, facts)
    # 엔진 상태에 `by_scenario`(시나리오 3)와 `by_month`(12달)를 더한 값입니다.
    assert preflight.worker_bytes(job, facts) == 16 + 24 * 12 + (3 + 12) * 8

    assert len(parsed) == 1, parsed
    assert facts.build_digest == "b" and facts.time_axis == 12 and facts.axes_defaults == {"NB": 2}
    assert facts.params_defaults == {"RATE": 0.5} and facts.outputs == ("out",)


def test_a_rewritten_runner_is_parsed_again(tmp_path) -> None:
    """같은 경로의 파일을 다시 쓰면 다시 읽습니다. 캐시의 키는 경로와 내용입니다."""
    from uju.build import layout

    build = _stub_build(tmp_path / "build")
    assert layout.BuildFacts.of(build).time_axis == 12
    text = (build / "main.py").read_text(encoding="utf-8").replace("TIME_AXIS = 12", "TIME_AXIS = 24")
    (build / "main.py").write_text(text, encoding="utf-8")
    assert layout.BuildFacts.of(build).time_axis == 24
    assert layout.BuildFacts.of(tmp_path / "nowhere").literals is None


# =============================================================================
# 계산 구간의 검사
# =============================================================================
#: 계산 구간의 이름이 한 상품에만 있는 모델입니다. 상품 B 만 빌드할 수 없습니다.
ONE_PRODUCT_SOURCE = '''\
"""계산 구간 이름이 한 상품에만 있는 모델."""
from enum import StrEnum

from uju import ModelSpec, Uju, case

__version__ = "1.0"


class Product(StrEnum):
    A = "A"
    B = "B"


class Model(Uju):
    uju_spec = ModelSpec(calc_origin="origin", products=Product)

    @case(Product.A)
    @property
    def origin(self) -> int:
        return 0

    def out(self, t: int) -> float:
        return float(t)
'''

#: 계산의 끝이 시간 축의 상한보다 뒤인 모델입니다.
LITERAL_END_SOURCE = '''\
"""리터럴 계산 끝이 상한을 넘는 모델."""
from uju import ModelSpec, Uju

__version__ = "1.0"


class Model(Uju):
    uju_spec = ModelSpec(calc_end="24", calc_end_max=8)

    def out(self, t: int) -> float:
        return float(t)
'''


@pytest.fixture()
def span_model(load_package, request):
    """계약을 지키지 않는 모델 패키지를 쓰고 import 합니다. `(모듈, Model, 패키지 폴더, 상품들)` 을 반환합니다."""
    source, products, package = request.param
    module, model_cls = load_package(package, source)
    return module, model_cls, Path(module.__file__).parent, products


SPAN_CASES = [
    pytest.param((ONE_PRODUCT_SOURCE, ("B",), "spanproductmodel"), "(product B)", id="name-in-one-product"),
    pytest.param((LITERAL_END_SOURCE, (), "spanliteralmodel"), "calc_end_max = 8", id="literal-end-beyond-cap"),
]


@pytest.mark.parametrize(("span_model", "needle"), SPAN_CASES, indirect=["span_model"])
def test_build_publish_and_check_refuse_the_same_span_contract(span_model, needle, tmp_path, capsys) -> None:
    """build, publish, check 가 같은 판정(`uju.build.contract`)을 씁니다. 발행한 모델이 빌드에서 실패하면 안 됩니다."""
    from uju.analysis.analyzer import ModelAnalyzer
    from uju.build import contract
    from uju.cli import publish_cmd
    from uju.cli.check import closure

    module, model_cls, package, products = span_model
    problems = contract.span_problems(model_cls, contract.declared_views(ModelAnalyzer(model_cls)))
    assert problems and needle in problems[0].message

    # 빌드할 상품들로 검사하고, 폴더에 쓰기 전에 중단합니다.
    with pytest.raises(ValueError, match=re.escape(needle)):
        builder.run(module, model_cls, tmp_path / "build", outputs=["out"], products=products)
    assert not (tmp_path / "build").exists()

    # 발행은 선언한 상품 전부로 검사합니다.
    with pytest.raises(ValueError, match=re.escape(needle)):
        publish_cmd._check_model(package, "1.0")

    # `uju check` 는 항목마다 `[error]` 를 적습니다.
    capsys.readouterr()
    closure.report_axis_contract(closure.Closure.build(ModelAnalyzer(model_cls)))
    assert needle in capsys.readouterr().err


#: 상품 둘이 정의 대부분을 함께 쓰는 모델입니다. 둘째 상품의 분석이 첫째 상품의 결과를 다시 씁니다.
SHARED_PRODUCTS_SOURCE = '''\
"""상품 둘이 정의를 함께 쓰는 모델."""
from enum import StrEnum

from uju import ModelSpec, Uju, case

__version__ = "1.0"


class Product(StrEnum):
    A = "A"
    B = "B"


class Model(Uju):
    uju_spec = ModelSpec(products=Product)

    @property
    def rate(self) -> float:
        return 0.5

    @case(Product.A)
    def step(self, t: int) -> float:
        return 1.0

    @case(Product.B)
    def step(self, t: int) -> float:
        return 2.0

    def acc(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.acc(t - 1) + self.step(t) * self.rate

    def out(self, t: int) -> float:
        return self.acc(t) + self.rate
'''


@pytest.mark.parametrize(
    "span_model", [pytest.param((SHARED_PRODUCTS_SOURCE, ("A", "B"), "sharedproductmodel"))], indirect=True
)
def test_later_products_reuse_shared_definitions(span_model) -> None:
    """뒤 상품의 분석은 앞 상품과 소스가 같은 정의를 다시 분석하지 않고, 결과는 따로 분석한 것과 같습니다."""
    from uju.analysis.analyzer import ModelAnalyzer
    from uju.build import contract

    _module, model_cls, _package, products = span_model
    views = contract.analyzers(model_cls, products)
    scratch = [ModelAnalyzer(model_cls, product=product) for product in products]
    assert [str(view.product) for view in views] == ["A", "B"]
    for view, fresh in zip(views, scratch, strict=True):
        assert view.gates and fresh.gates
        assert {name: dataclasses.asdict(info) for name, info in view.attributes.items()} == {
            name: dataclasses.asdict(info) for name, info in fresh.attributes.items()
        }
        assert view.topological_sort(include_weak=True) == fresh.topological_sort(include_weak=True)
    # `step` 만 상품마다 다르고, 그것을 읽는 `acc` 는 원문이 같아 다시 씁니다.
    assert views[1].reuse.reused >= 3
    assert views[1].reuse.analyzed == 1
