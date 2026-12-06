"""Reviewed Python resolver constraints bind every bench install path.

On 2026-12-01 holidays 0.110 moved to python-dateutil>=4,<5. ERPNext's
floating ``holidays~=0.87`` let a fresh ``bench get-app erpnext`` upgrade
python-dateutil over Frappe's ``~=2.9.0.post0`` pin. The fail-closed
``uv pip check`` then refused Native lifecycle, Foundation runtime and the
product image on e850336. One reviewed constraints file, exported as both
UV_CONSTRAINT and PIP_CONSTRAINT, now binds the three paths identically.
These contracts keep it narrow, wired everywhere and paired with pip check.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONSTRAINTS = ROOT / "tools" / "foundation" / "python-constraints.txt"


def _requirements() -> list[str]:
    return [line.strip() for line in CONSTRAINTS.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


class ConstraintFileTests(unittest.TestCase):
    def test_constraints_are_exact_reviewed_pins_only(self):
        requirements = _requirements()
        self.assertEqual(requirements, ["holidays==0.109"])
        for requirement in requirements:
            # Exact pins only: no ranges, URLs, markers, includes or option lines.
            self.assertRegex(requirement, r"^[A-Za-z0-9][A-Za-z0-9._-]*==[0-9][0-9A-Za-z.]*$")

    def test_constraints_never_override_frappes_own_dateutil_pin(self):
        # Frappe 988e54f3 governs python-dateutil (~=2.9.0.post0); the fix is to
        # keep holidays compatible with it, not to move or relax dateutil.
        names = {re.split(r"[=<>~!]", r, 1)[0].lower() for r in _requirements()}
        self.assertNotIn("python-dateutil", names)

    def test_pre_overlay_constraints_do_not_conflict_with_upstream_filelock(self):
        # bench init resolves unmodified Frappe before the security overlay.
        self.assertFalse(any(pin.lower().startswith("filelock==") for pin in _requirements()))

    def test_file_is_lf_and_documents_the_trigger(self):
        data = CONSTRAINTS.read_bytes()
        self.assertNotIn(b"\r", data)
        text = data.decode("utf-8")
        for marker in ("holidays 0.110", "python-dateutil>=4,<5", "python-dateutil~=2.9.0.post0",
                       "46777519997", "uv pip check"):
            self.assertIn(marker, text)


class WiringTests(unittest.TestCase):
    def _assert_env_wiring(self, relative: str):
        text = (ROOT / relative).read_text(encoding="utf-8")
        self.assertRegex(text, r"PYTHON_CONSTRAINTS = ROOT / ['\"]tools['\"] / ['\"]foundation['\"] / ['\"]python-constraints\.txt['\"]")
        self.assertIn("UV_CONSTRAINT=str(PYTHON_CONSTRAINTS)", text)
        self.assertIn("PIP_CONSTRAINT=str(PYTHON_CONSTRAINTS)", text)
        # The constraint never replaces the fail-closed dependency check.
        self.assertIsNotNone(re.search(r"uv['\"],\s*['\"]pip['\"],\s*['\"]check['\"]", text),
                             f"{relative} must keep the fail-closed uv pip check")

    def test_native_lifecycle_binds_constraints_and_keeps_pip_check(self):
        self._assert_env_wiring("tools/native/run_native.py")

    def test_foundation_runtime_binds_constraints_and_keeps_pip_check(self):
        self._assert_env_wiring("tools/foundation/runtime_install.py")

    def test_product_image_binds_constraints_before_bench_in_builder_only(self):
        text = (ROOT / "product" / "app.Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY tools/foundation/python-constraints.txt /product/python-constraints.txt", text)
        builder = text.index("FROM product-base AS builder")
        runtime = text.index("FROM product-base AS runtime")
        env = text.index("ENV UV_CONSTRAINT=/product/python-constraints.txt")
        self.assertIn("PIP_CONSTRAINT=/product/python-constraints.txt", text[env:env + 200])
        copy = text.index("COPY tools/foundation/python-constraints.txt")
        bench_init = text.index("bench init /home/frappe/bench")
        get_app = text.index("bench get-app --skip-assets")
        self.assertTrue(builder < copy < env < bench_init < get_app < runtime)
        # The runtime stage must not inherit resolver configuration.
        self.assertNotIn("UV_CONSTRAINT", text[runtime:])
        self.assertIn("uv pip check --python /home/frappe/bench/env/bin/python", text[bench_init:runtime])

    def test_build_context_and_workflow_triggers_include_the_constraints(self):
        self.assertIn("!tools/foundation/python-constraints.txt",
                      (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines())
        for workflow in ("native-lifecycle.yml", "product-image.yml"):
            with self.subTest(workflow=workflow):
                text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
                self.assertIn("      - tools/foundation/python-constraints.txt\n", text)
        # Foundation runtime already watches tools/foundation/**.
        self.assertIn("      - tools/foundation/**\n",
                      (ROOT / ".github" / "workflows" / "foundation-runtime.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
