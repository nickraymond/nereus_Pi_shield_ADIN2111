"""Build the N6 ROMFS0 image: OpenMV v5.0.1's stock romfs0.img entries, then the urchin m2 and m3 N6 files.

Uses urchin_detector_pipeline's app/bench/romfs.py (main @ cad4d76c, `romfs.with_ours`), copied next to this file
at run time. Same route as that repo's N6Board (D82): stock entries byte for byte and in order, then ours.
Run 2026-12-06: image 15,037,248 bytes, sha256 490160d292bb70b06cafbe204c425a0e407c35c67b0432cc0c24cdc212ecad92.
"""
import hashlib
import romfs  # git -C ~/Documents/GitHub/urchin_detector_pipeline show cad4d76c:app/bench/romfs.py > romfs.py

DATA = "/Users/nickbuemond/NereusData/urchin_detector_pipeline"
STOCK = DATA + "/bench_app/bench/firmware/v5.0.1/romfs0.img"           # sha256 16a4e3bc…85f1, 17 entries
F = DATA + "/bench_app_3/fit/%s/targets/n6/model_int8.tflite"           # ST Edge AI Core v4.0.0, --relocatable
MODELS = ["rc1-yolox-nano-relu6-conv-256-c1", "rc1m3-yoloxproto-nano-conv-256-c1"]  # m2 detector, m3 segmenter

raw = open(STOCK, "rb").read()
stock, n = romfs.decode(raw)
assert romfs.encode(stock) == raw[:n]
ours = [romfs.Entry(k + ".tflite", open(F % k, "rb").read(), romfs.default_align(k + ".tflite")) for k in MODELS]
img = romfs.with_ours(stock, ours, 0x01800000)
open("n6_romfs0_stock_m2_m3.img", "wb").write(img)
print(len(img), hashlib.sha256(img).hexdigest())
