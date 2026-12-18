"""Run the exported offline regression suite using synthetic installer identities."""
import os,sys,unittest
from pathlib import Path
r=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(r/'control'/'tests'),str(r/'control')]
import test_support
suite=unittest.defaultTestLoader.discover(str(r/'control'/'tests'),pattern='test_*.py')
raise SystemExit(not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful())
