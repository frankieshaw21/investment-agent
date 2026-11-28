# Build on each target OS: python -m PyInstaller --noconfirm DataBoard.spec
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [('web/templates', 'web/templates'), ('web/static', 'web/static')]
binaries = []
hiddenimports = []
# These libraries load providers/backends dynamically.
for package in ('chromadb', 'langgraph', 'langchain', 'langchain_openai', 'akshare'):
    package_data, package_binaries, package_imports = collect_all(package)
    datas += package_data
    binaries += package_binaries
    hiddenimports += package_imports
hiddenimports += collect_submodules('webview.platforms')
# The tool registry resolves these modules lazily at runtime.
hiddenimports += collect_submodules('tools')
a = Analysis(['main.py'], pathex=[], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, hookspath=[], runtime_hooks=[],
             excludes=['webview.platforms.gtk', 'webview.platforms.qt'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='DataBoard',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='DataBoard')
if sys.platform == 'darwin':
    app = BUNDLE(coll, name='DataBoard.app', bundle_identifier='com.databoard.desktop',
                 info_plist={'NSHighResolutionCapable': True})
