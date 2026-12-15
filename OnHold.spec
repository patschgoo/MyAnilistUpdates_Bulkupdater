# PyInstaller build for OnHold.exe (one file, opens the app in your browser).
# Build: pyinstaller OnHold.spec   ->  dist/OnHold.exe
a = Analysis(
    ["onhold_app.py"],
    datas=[("app", "app"), ("config.example.json", ".")],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="OnHold",
    console=True,  # the black window: closing it stops the app
    upx=False,
    icon="icons/onhold.ico",
)
