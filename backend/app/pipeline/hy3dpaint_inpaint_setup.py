# Windows build of Tencent's mesh_inpaint_processor (their compile_mesh_painter.sh is Linux-only). Run from DifferentiableRenderer.
from pybind11.setup_helpers import Pybind11Extension, build_ext
from setuptools import setup

setup(name="mesh_inpaint_processor", ext_modules=[Pybind11Extension("mesh_inpaint_processor", ["mesh_inpaint_processor.cpp"],
                                                                     cxx_std=17, extra_compile_args=["/O2"])],
      cmdclass={"build_ext": build_ext}, script_args=None)
