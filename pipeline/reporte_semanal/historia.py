"""importar-historia: copia al estado las fotos JSON de semanas viejas (las de la investigación), si no existen."""

import glob
import json
import os
import shutil


def importar(ctx, desde):
    n = 0
    for p in sorted(glob.glob(os.path.join(os.path.expanduser(desde), "20??-??-??.json"))):
        dst = os.path.join(ctx.estado, os.path.basename(p))
        if not os.path.exists(dst):
            json.load(open(p))   # que sea JSON válido
            shutil.copy2(p, dst)
            n += 1
    ctx.log("importar-historia: %d fotos nuevas" % n)
    return n
