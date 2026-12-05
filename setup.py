"""Build wheels in a fresh directory so old build/lib files cannot ship."""
import tempfile

from setuptools import setup
from setuptools.command.build import build


class IsolatedBuild(build):
    def initialize_options(self):
        super().initialize_options()
        self._temporary_build = tempfile.TemporaryDirectory(prefix="novus-rag-build-")
        self.build_base = self._temporary_build.name


setup(cmdclass={"build": IsolatedBuild})
