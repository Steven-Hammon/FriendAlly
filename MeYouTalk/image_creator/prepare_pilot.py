"""Prepare fixed, reproducible mouth crops and freeze the working references.

Initial Sarah landmarks come from the inspected input-readiness report. A later
setup UI can supply corrected corners; no generic detector is claimed here.
"""
import json
from pathlib import Path
import shutil

import cv2
import numpy as np

ROOT=Path(__file__).resolve().parent
WORKSPACE=ROOT.parent
POSES=['rest','closed','ee','eh','ah','oh','oo','fv','l','neutral','sz','th','sh']
CROP=(136,100,256,256)


def normalized_transform(corners,center=(263.,223.),mouth_width=142.):
    left,right=np.asarray(corners,dtype=np.float64)
    delta=right-left
    distance=np.linalg.norm(delta)
    if distance<5:raise ValueError('Lip corners are too close')
    scale=mouth_width/distance
    dx,dy=delta/distance
    linear=scale*np.array([[dx,dy],[-dy,dx]])
    translation=np.asarray(center)-linear@((left+right)/2)
    return np.column_stack([linear,translation])


def checked_copy(source,target):
    import hashlib
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    if target.exists():
        if digest(source)!=digest(target):raise ValueError('Frozen reference differs: '+str(target))
    else:shutil.copy2(source,target)


def main():
    from PIL import Image,ImageDraw
    reference=ROOT/'references/poppy-expanded13';reference.mkdir(parents=True,exist_ok=True)
    for name in POSES:checked_copy(WORKSPACE/'assets/poppy-mouths-v2'/(name+'.png'),reference/(name+'.png'))
    source=cv2.imread(str(WORKSPACE/'Sarah.png'))
    report=json.loads((ROOT/'inputs/sarah/input-readiness.json').read_text())
    transform=normalized_transform(report['source_mouth_seed']['corners'])
    normalized=cv2.warpAffine(source,transform,(512,512),flags=cv2.INTER_LANCZOS4,borderMode=cv2.BORDER_REFLECT_101)
    x,y,w,h=CROP
    folder=ROOT/'inputs/sarah';folder.mkdir(parents=True,exist_ok=True)
    cv2.imwrite(str(folder/'normalized-512.png'),normalized)
    cv2.imwrite(str(folder/'mouth-256.png'),normalized[y:y+h,x:x+w])
    refcrop=reference/'crops';refcrop.mkdir(exist_ok=True)
    for name in POSES:
        image=cv2.imread(str(reference/(name+'.png')))
        image=cv2.resize(image,(512,512),interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(refcrop/(name+'.png')),image[y:y+h,x:x+w])
    canonical_to_first=np.vstack([report['source_to_first_frame_estimate'],[0,0,1]])@np.linalg.inv(np.vstack([transform,[0,0,1]]))
    cfg=json.loads((WORKSPACE/'poppy-avatar.json').read_text())
    cfg.update(reference_to_first_frame=canonical_to_first[:2].tolist(),
               tracking_roi=report['nose_tracking_probe']['roi'],tracking_search_pixels=20,
               notes='Sarah pilot calibration from inspected lip corners, feature alignment and nose-tracking probe; overlay preview still required.')
    (folder/'avatar-calibration.json').write_text(json.dumps(cfg,indent=2))
    (folder/'normalization.json').write_text(json.dumps({'source':str(WORKSPACE/'Sarah.png'),
          'source_to_canonical':transform.tolist(),'canonical_to_source':cv2.invertAffineTransform(transform).tolist(),
          'crop':list(CROP),'reference_size':512,'mouth_width':142.,'landmark_status':'visual seed'},indent=2))
    board=Image.new('RGB',(1024,296),'#17202c');draw=ImageDraw.Draw(board)
    files=[folder/'mouth-256.png']+[refcrop/(p+'.png') for p in ['closed','th','oo']]
    for i,(file,label) in enumerate(zip(files,['Sarah target','Reference: closed','Reference: TH','Reference: OO'])):
        board.paste(Image.open(file).convert('RGB'),(i*256,40));draw.text((i*256+10,12),label,fill='white')
    board.save(folder/'pilot-inputs.png')
    print('Prepared Sarah crop and frozen 13-image reference library',flush=True)


if __name__=='__main__':main()
