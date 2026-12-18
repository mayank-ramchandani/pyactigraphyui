"""Protect the deployed Python 3.9 backend from incompatible type annotations."""
import ast
import unittest
from pathlib import Path
from typing import Optional, get_type_hints

BACKEND = Path(__file__).resolve().parents[1]


class Python39CompatibilityTest(unittest.TestCase):
    def test_backend_python39_syntax_and_annotations(self):
        # On Python >=3.10 the `X | None` syntax works at runtime; on 3.9 it
        # can parse but raises TypeError on evaluation. FastAPI evaluates
        # route annotations, so postponed annotations alone are not a fix.
        # Restrict the additional guard to type annotations, not valid bitwise
        # operations in the implementation.
        violations = []
        for path in sorted(BACKEND.rglob("*.py")):
            if {"tests", "__pycache__"}.intersection(path.relative_to(BACKEND).parts):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path),
                             feature_version=(3, 9))
            for node in ast.walk(tree):
                annotation = None
                if isinstance(node, (ast.arg, ast.AnnAssign)):
                    annotation = node.annotation
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    annotation = node.returns
                if annotation is not None and any(
                        isinstance(child, ast.BinOp) and isinstance(child.op, ast.BitOr)
                        for child in ast.walk(annotation)):
                    violations.append(f"{path.relative_to(BACKEND)}:{node.lineno}")
        self.assertEqual(violations, [], "Use typing.Optional/Union in Python 3.9 backend annotations")

    def test_consumer_route_annotation_and_registration(self):
        from fastapi import FastAPI
        from backend.consumer_wearable_import import router, start_consumer_wearable_conversion

        self.assertEqual(get_type_hints(start_consumer_wearable_conversion)["jobId"],
                         Optional[str])
        app = FastAPI()
        app.include_router(router)
        paths = app.openapi()["paths"]
        self.assertIn("get", paths["/api/jobs/consumer-wearable/convert"])
        self.assertIn("post", paths["/api/jobs/consumer-wearable/convert"])
        self.assertIn("get", paths["/api/jobs/{job_id}/consumer-wearable/{artifact}"])


if __name__ == "__main__":
    unittest.main()
