"""Operator helper must not disclose secrets into automated/noninteractive logs."""
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT=Path(__file__).resolve().parents[1]/'webhook_operator.py'
PYTHON=sys.executable
class OperatorTests(unittest.TestCase):
 def test_token_display_refuses_noninteractive_output(self):
  r=subprocess.run([PYTHON,str(SCRIPT),'--show-verification-token'],capture_output=True,text=True)
  self.assertEqual(r.returncode,2)
  self.assertIn('Refusing to reveal',r.stderr)
  self.assertEqual(r.stdout,'')

if __name__=='__main__':unittest.main()
