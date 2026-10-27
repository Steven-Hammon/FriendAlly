"""Native, offline two-reference Qwen-Image-2.1 pilot; no ComfyUI dependency."""
import argparse
import hashlib
import importlib.metadata
import json
import logging
import os
from pathlib import Path
import threading
import time

os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
os.environ['TOKENIZERS_PARALLELISM']='false'

import numpy as np
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parent
POSE_DESCRIPTION={
 'closed':'M/B/P: both lips gently compressed together along the entire seam, no opening and no visible teeth.',
 'th':'TH as in think: lips slightly parted and a small tongue tip just between the front teeth, barely visible; not a tongue-out expression.',
 'oo':'OO as in moon: lips rounded gently forward around a very small opening, no teeth, no smile or exaggerated kiss.',
 'ee':'EE as in see: lips slightly spread horizontally, jaw nearly closed, a thin coherent band of natural front teeth with a narrow dark gap. Clearly narrower opening than EH; not a smile or broad grin.',
 'eh':'EH as in bed: a moderately open horizontal oval, relaxed corners, small upper tooth row and low relaxed tongue visible inside. More open than EE, less tall than AH.',
 'ah':'AH as in father: clearly open in a vertically tall oval, relaxed lips, visible dark cavity and low relaxed tongue, modest upper front teeth. Make the opening unambiguously taller than EH; no smile.',
 'oh':'OH as in oh: a medium round O-shaped opening with gently protruding lips, noticeably larger and more open than tight OO. No sideways stretch, teeth mostly hidden.',
 'fv':'F/V: upper front incisors gently TOUCH the inner edge of the LOWER LIP. Curl the lower lip slightly inward so contact is visible. No dark gap between the upper incisors and the touching lower lip. Jaw nearly closed; no tongue.',
 'l':'L: slightly open mouth, tongue tip visibly lifted to touch the gum ridge immediately BEHIND the upper front incisors, inside the mouth. Do not put the tongue between the teeth or outside the lips: this is L, not TH.',
 'neutral':'Relaxed softly speaking mouth: lips slightly apart in a shallow horizontal opening, neutral corners, almost closed jaw. Mostly dark inside, at most a tiny upper-tooth hint. Much smaller opening than EH; not closed and not a smile.',
 'sz':'S/Z: mouth very narrowly open with teeth close together, a thin glimpse of front teeth and a tiny dark gap, neutral corners. Width close to resting lips, much less tooth exposure than EE. No smile, tongue hidden.',
 'sh':'SH/CH: jaw nearly closed, lips softly rounded forward around a small oval slit. Slightly wider and flatter than tight OO, less open than OH, tiny upper-tooth glimpse behind the lips. No broad tooth band, tongue hidden; no kiss or pout.',
}
COMMON=('Image 1 (<image1>) is the EDIT TARGET and defines the human identity, natural human lip color, '
        'lip texture, skin, lighting and framing. Image 2 (<image2>) is ONLY a mouth-articulation reference. '
        'Keep Image 1 unchanged except its lips and mouth interior. Give Image 1 the same pronunciation pose '
        'as Image 2: {pose} Preserve the original mouth center and this person\'s realistic human lip, '
        'tooth and tongue style. Do not copy the cartoon character, skin, colors, lighting, nose or '
        'background from Image 2. Keep the nose, chin, jaw outline, cheeks and head position fixed. '
        'Do not add a smile or change emotion. Return only the edited Image 1 at the same framing.')
POSE_DESCRIPTION_V2={
 **POSE_DESCRIPTION,
 'th':('Open the mouth slightly and show a clearly visible SMALL PINK TONGUE TIP between the upper '
       'and lower front incisors, touching them from the front, as in the TH sound. The tongue tip '
       'must be visible, not hidden behind the upper teeth. A teeth-only opening is incorrect. '
       'Keep the tongue within the lip outline, not a playful tongue-out gesture.'),
 'oo':('Narrow the lips to roughly 60 percent of their resting width, bring the lip corners inward '
       'and gently project the lips forward to form a SMALL ROUND O-SHAPED HOLE. The hole must be '
       'clearly visible and round, not a horizontal slit or closed lips. Say OO as in moon. '
       'No teeth visible; follow the rounded opening proportions in Image 2.'),
}
COMMON_V2=('Edit ONLY the mouth of <image1>: {pose} Use <image2> as the articulation/geometry guide, '
       'matching its mouth-opening proportions, tongue placement and lip rounding. The output must '
       'remain a realistic photograph of the person in <image1>, retaining her own lip color and '
       'texture, skin and lighting. Change the mouth geometry enough to make the requested sound '
       'unambiguous. Keep the mouth center, nose, cheeks, chin outline and framing fixed. '
       'Do not copy the cartoon skin, lip style or identity from <image2>. Return only edited <image1>.')
POSE_DESCRIPTION_V3={
 **POSE_DESCRIPTION_V2,
 'ah':('AH as in father during quiet ordinary conversation: a MODERATELY open, relaxed oval mouth, '
       'slightly taller than EH but with a small jaw opening. The dark opening should be wider than '
       'it is tall, approximately twice as wide as tall. Show a little upper front teeth and a low '
       'relaxed tongue inside. Use about HALF the vertical opening shown in Image 2. '
       'No yawning, shouting, surprised expression or tall gaping mouth. Keep the chin and jaw fixed.'),
}
COMMON_V3=('Edit ONLY the mouth of <image1>: {pose} Use <image2> to identify the pronunciation, '
       'tongue placement and lip rounding, but NOT its exaggerated opening size. Use restrained '
       'conversational articulation that remains clearly visible. The output must remain a realistic '
       'photograph of the person in <image1>, retaining her own lip color and texture, skin and lighting. '
       'Keep the mouth center, nose, cheeks, chin outline and framing fixed. Do not copy the cartoon '
       'skin, lip style or identity from <image2>. Return only edited <image1>.')


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_json(path,value):
    Path(path).write_text(json.dumps(value,indent=2),encoding='utf-8')


def mouth_mask(size=256,pose=None):
    yy,xx=np.mgrid[:size,:size]
    radius=np.sqrt(((xx-127.)/90.)**2+((yy-123.)/66.)**2)
    base=np.clip((1-radius)/(13./66.),0,1).astype(np.float32)
    if pose=='ah':
        # Large AH edits extend downwards. Keep the original upper boundary so
        # adding lower-lip room does not expand the edit up across the nose.
        lower=np.sqrt(((xx-127.)/90.)**2+((yy-160.)/80.)**2)
        base=np.maximum(base,np.clip((1-lower)/(13./80.),0,1))
    return base


def export_pose(source,generated,pose=None):
    original=np.asarray(source.convert('RGB'),dtype=np.uint8)
    edited=np.asarray(generated.convert('RGB').resize(source.size,Image.Resampling.LANCZOS),dtype=np.uint8)
    alpha=mouth_mask(pose=pose)[...,None]
    blended=(edited.astype(np.float32)*alpha+original.astype(np.float32)*(1-alpha)).round().clip(0,255).astype(np.uint8)
    if not np.array_equal(blended[alpha[...,0]==0],original[alpha[...,0]==0]):
        raise AssertionError('Export changed protected pixels')
    return Image.fromarray(blended)


class MemoryProbe:
    def __init__(self,torch):
        self.torch=torch;self.done=threading.Event();self.system_gpu_used_mib=[];self.rss_mib=[]
    def start(self):
        import psutil
        process=psutil.Process()
        def sample():
            while not self.done.is_set():
                free,total=self.torch.cuda.mem_get_info()
                self.system_gpu_used_mib.append((total-free)/2**20)
                self.rss_mib.append(process.memory_info().rss/2**20)
                self.done.wait(.1)
        self.thread=threading.Thread(target=sample,daemon=True);self.thread.start();return self
    def stop(self):
        self.done.set();self.thread.join(timeout=2)
        return {'peak_system_gpu_used_mib':max(self.system_gpu_used_mib,default=0),
                'peak_process_host_rss_mib':max(self.rss_mib,default=0),
                'gpu_scope':'System usage includes other processes and driver; Torch peaks are separate.'}


def load_pipeline(model,quantization):
    import torch
    from diffusers import QwenImage21Pipeline,QwenImage21Transformer2DModel,BitsAndBytesConfig
    from transformers import Qwen3VLForConditionalGeneration,BitsAndBytesConfig as EncoderQuant
    common={'local_files_only':True,'dtype':torch.bfloat16}
    if quantization.startswith('nf4-turbo-'):                     # nf4-turbo-Q6_K / nf4-turbo-Q8_0
        return load_turbo(model,common,TURBO_DIR/TURBO_FILES[quantization.removeprefix('nf4-turbo-')])
    if quantization=='bf16-offload':
        pipe=QwenImage21Pipeline.from_pretrained(str(model),**common)
        pipe.enable_model_cpu_offload(device='cuda:0')
    elif quantization=='int8-offload':
        encoder=Qwen3VLForConditionalGeneration.from_pretrained(str(model/'text_encoder'),
              dtype=torch.bfloat16,quantization_config=EncoderQuant(load_in_8bit=True),
              device_map={'':'cuda:0'},local_files_only=True)
        # Stage one component at a time, including during initial quantization.
        encoder.to('cpu');torch.cuda.empty_cache()
        transformer=QwenImage21Transformer2DModel.from_pretrained(str(model/'transformer'),
              dtype=torch.bfloat16,quantization_config=BitsAndBytesConfig(load_in_8bit=True),local_files_only=True)
        transformer.to('cpu');torch.cuda.empty_cache()
        pipe=QwenImage21Pipeline.from_pretrained(str(model),text_encoder=encoder,transformer=transformer,**common)
        pipe.enable_model_cpu_offload(device='cuda:0')
    else:
        # Native NF4 for both model classes. Quantized artifacts remain local to
        # this worker; the original published checkpoint is never modified.
        cfg={'load_in_4bit':True,'bnb_4bit_quant_type':'nf4','bnb_4bit_compute_dtype':torch.bfloat16,
             'bnb_4bit_use_double_quant':True}
        encoder=Qwen3VLForConditionalGeneration.from_pretrained(str(model/'text_encoder'),
              dtype=torch.bfloat16,quantization_config=EncoderQuant(**cfg),device_map={'':'cuda:0'},local_files_only=True)
        transformer=QwenImage21Transformer2DModel.from_pretrained(str(model/'transformer'),
              dtype=torch.bfloat16,quantization_config=BitsAndBytesConfig(**cfg),local_files_only=True)
        pipe=QwenImage21Pipeline.from_pretrained(str(model),text_encoder=encoder,transformer=transformer,**common)
        if quantization=='nf4-offload':pipe.enable_model_cpu_offload(device='cuda:0')
        else:pipe.to('cuda:0')
    pipe.set_progress_bar_config(disable=True)
    return pipe


# Qwen-Image-2.1-Turbo (Qwen's 8-step checkpoint) as unsloth's Q8_0 GGUF of its transformer. Its text encoder is
# bit-identical to the base model's and its VAE the same weights in BF16, so those come from the base folder.
TURBO_DIR=Path(__file__).resolve().parent/'models/Qwen-Image-2.1-Turbo-GGUF'
TURBO_FILES={'Q6_K':'qwen-image-2.1-turbo-Q6_K.gguf','Q8_0':'qwen-image-2.1-turbo-Q8_0.gguf'}   # 12 GB cards / 16 GB+
TURBO_SIGMAS=[1.0,0.978453,0.95418,0.926626,0.89508,0.845148,0.704534,0.414568]   # Turbo's model_index.json


FP8_TEXT_ENCODER=Path(__file__).resolve().parent/'models/Qwen-Image-2.1-text_encoder-FP8'


def text_encoder_dir(model):
    """Qwen-Image-2.1's text encoder: unsloth's FP8 file (Fast; the same 750 tensors, the big ones in FP8, upcast on
    load) given the base config and a hard-linked model.safetensors name, else the base model's own."""
    fp8=FP8_TEXT_ENCODER/'Qwen-Image-2.1-text_encoder-FP8.safetensors'
    if not fp8.is_file():
        return model/'text_encoder'
    import os,shutil
    for name in ('config.json','generation_config.json'):
        if not (FP8_TEXT_ENCODER/name).is_file() and (model/'text_encoder'/name).is_file():
            shutil.copy2(model/'text_encoder'/name,FP8_TEXT_ENCODER/name)
    if not (FP8_TEXT_ENCODER/'model.safetensors').is_file():
        try:os.link(fp8,FP8_TEXT_ENCODER/'model.safetensors')
        except OSError:shutil.copy2(fp8,FP8_TEXT_ENCODER/'model.safetensors')
    return FP8_TEXT_ENCODER


def load_turbo(model,common,gguf_file):
    import torch
    from diffusers import (FlowMatchEulerDiscreteScheduler,GGUFQuantizationConfig,QwenImage21Pipeline,
                           QwenImage21Transformer2DModel)
    from transformers import Qwen3VLForConditionalGeneration,BitsAndBytesConfig as EncoderQuant
    if not gguf_file.is_file():
        raise RuntimeError(f'The Turbo model file is missing: {gguf_file}')
    cfg={'load_in_4bit':True,'bnb_4bit_quant_type':'nf4','bnb_4bit_compute_dtype':torch.bfloat16,
         'bnb_4bit_use_double_quant':True}
    encoder=Qwen3VLForConditionalGeneration.from_pretrained(str(text_encoder_dir(model)),
          dtype=torch.bfloat16,quantization_config=EncoderQuant(**cfg),device_map={'':'cuda:0'},local_files_only=True)
    transformer=QwenImage21Transformer2DModel.from_single_file(str(gguf_file),config=str(model),
          subfolder='transformer',quantization_config=GGUFQuantizationConfig(compute_dtype=torch.bfloat16),
          torch_dtype=torch.bfloat16,local_files_only=True)
    # diffusers dequantizes GGUF weights inside Linear layers only; the text RMSNorm reads its (BF16, stored as
    # raw bytes) weight directly, so give such weights their values up front.
    from diffusers.quantizers.gguf.utils import GGUFParameter,dequantize_gguf_tensor
    for module in transformer.modules():
        if isinstance(module,torch.nn.Linear):
            continue
        for name,p in list(module.named_parameters(recurse=False)):
            if isinstance(p,GGUFParameter):
                setattr(module,name,torch.nn.Parameter(dequantize_gguf_tensor(p).to(torch.bfloat16),requires_grad=False))
    scheduler=FlowMatchEulerDiscreteScheduler.from_pretrained(str(model),subfolder='scheduler',
          use_dynamic_shifting=False,shift_terminal=None,local_files_only=True)
    pipe=QwenImage21Pipeline.from_pretrained(str(model),text_encoder=encoder,transformer=transformer,
          scheduler=scheduler,sample_sigmas=TURBO_SIGMAS,**common)
    pipe.enable_model_cpu_offload(device='cuda:0')
    pipe.set_progress_bar_config(disable=True)
    return pipe


def contact_sheet(folder,source,poses,reference):
    width=1024;row_height=292
    board=Image.new('RGB',(width,row_height*len(poses)),'#17202c');draw=ImageDraw.Draw(board)
    for row,pose in enumerate(poses):
        images=[source,Image.open(reference/(pose+'.png')),Image.open(folder/'raw'/(pose+'.png')),
                Image.open(folder/'patches256'/(pose+'.png'))]
        labels=['Target original','Reference geometry','Raw model edit','Masked export']
        for col,(im,label) in enumerate(zip(images,labels)):
            board.paste(im.convert('RGB').resize((256,256)),(col*256,row*row_height+36))
            draw.text((col*256+8,row*row_height+10),pose+' / '+label,fill='white')
    board.save(folder/'contact-sheet.png')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avatar',choices=['sarah','poppy'],default='sarah')
    parser.add_argument('--poses',nargs='+',choices=[*POSE_DESCRIPTION,'all'],default=['closed','th','oo'])
    parser.add_argument('--resolution',type=int,choices=[256,512,1024],default=512)
    parser.add_argument('--quantization',choices=['bf16-offload','int8-offload','nf4','nf4-offload'],default='bf16-offload')
    parser.add_argument('--steps',type=int,default=40)
    parser.add_argument('--seed',type=int,default=4192)
    parser.add_argument('--prompt-version',choices=['v1','v2','v3'],default='v1')
    parser.add_argument('--output',default=None)
    args=parser.parse_args()
    if 'all' in args.poses:
        if len(args.poses)!=1:parser.error('Use --poses all by itself')
        args.poses=list(POSE_DESCRIPTION)
    if len(set(args.poses))!=len(args.poses):parser.error('Duplicate poses are not allowed')
    import torch
    torch.set_num_threads(4)
    class CastNoticeFilter(logging.Filter):
        def filter(self,record):return not record.getMessage().startswith('MatMul8bitLt: inputs will be cast')
    logging.getLogger('bitsandbytes.autograd._functions').addFilter(CastNoticeFilter())
    if not torch.cuda.is_available():raise RuntimeError('CUDA is required for this pilot')
    model=ROOT/'models/Qwen-Image-2.1'
    if not (model/'provenance.json').is_file():raise RuntimeError('Finish download_models.py before running the pilot')
    reference=ROOT/'references/poppy-expanded13/crops'
    source_path=ROOT/'inputs/sarah/mouth-256.png' if args.avatar=='sarah' else reference/'rest.png'
    full_path=ROOT/'inputs/sarah/normalized-512.png' if args.avatar=='sarah' else ROOT/'references/poppy-expanded13/rest.png'
    source=Image.open(source_path).convert('RGB')
    full=Image.open(full_path).convert('RGB').resize((512,512),Image.Resampling.LANCZOS)
    suffix='-'+args.prompt_version if args.prompt_version!='v1' else ''
    folder=Path(args.output).resolve() if args.output else ROOT/'runs'/f'base-{args.quantization}-{args.resolution}{suffix}'/args.avatar
    for sub in ['raw','patches256','runtime-images']:(folder/sub).mkdir(parents=True,exist_ok=True)
    full.save(folder/'runtime-images/rest.png')
    report={'status':'loading','avatar':args.avatar,'quantization':args.quantization,
            'resolution':args.resolution,'prompt_version':args.prompt_version,'requested_steps':args.steps,'source_sha256':digest(source_path),
            'model':json.loads((model/'provenance.json').read_text()),'results':[],
            'versions':{p:importlib.metadata.version(p) for p in ['torch','diffusers','transformers','accelerate','bitsandbytes','peft']},
            'integration_status':'Partial generation; manifest is published only when all twelve edits are complete'}
    save_json(folder/'report.json',report)
    begin=time.perf_counter();probe=MemoryProbe(torch).start()
    try:
        print(f'Loading {args.quantization} editor; {args.avatar}, {args.resolution}px',flush=True)
        torch.cuda.reset_peak_memory_stats()
        pipe=load_pipeline(model,args.quantization)
        torch.cuda.synchronize()
        report['load_seconds']=time.perf_counter()-begin
        report['load_peak_allocated_mib']=torch.cuda.max_memory_allocated()/2**20
        report['load_peak_reserved_mib']=torch.cuda.max_memory_reserved()/2**20
        save_json(folder/'report.json',report)
        print(f"Loaded in {report['load_seconds']:.1f}s",flush=True)
        for pose in args.poses:
            template={'v1':COMMON,'v2':COMMON_V2,'v3':COMMON_V3}[args.prompt_version]
            descriptions={'v1':POSE_DESCRIPTION,'v2':POSE_DESCRIPTION_V2,'v3':POSE_DESCRIPTION_V3}[args.prompt_version]
            prompt=template.format(pose=descriptions[pose])
            if args.avatar=='poppy':
                prompt=prompt.replace('realistic photograph of the person','rendering of the same stylized character')
                prompt=prompt.replace('human','stylized character').replace('cartoon character, ','reference character, ')
                prompt=prompt.replace('cartoon skin, lip style or identity','skin, lip style or identity')
            seed=args.seed+list(POSE_DESCRIPTION).index(pose)
            torch.cuda.reset_peak_memory_stats();started=time.perf_counter();step_times=[]
            def step_end(pipeline,step,timestep,kwargs):
                torch.cuda.synchronize();step_times.append(time.perf_counter()-started)
                if step in (0,9,19,29,39):print(f'{pose}: step {step+1}, {step_times[-1]:.1f}s',flush=True)
                return kwargs
            print(f'Generating {pose}',flush=True)
            with torch.inference_mode():
                result=pipe(prompt=prompt,image=[source,Image.open(reference/(pose+'.png')).convert('RGB')],
                    width=args.resolution,height=args.resolution,output_resolution=args.resolution,
                    num_inference_steps=args.steps,true_cfg_scale=1.,use_kv_cache=True,
                    generator=torch.Generator('cpu').manual_seed(seed),callback_on_step_end=step_end).images[0]
            torch.cuda.synchronize();elapsed=time.perf_counter()-started
            result.save(folder/'raw'/(pose+'.png'))
            patch=export_pose(source,result,pose);patch.save(folder/'patches256'/(pose+'.png'))
            canvas=full.copy();canvas.paste(patch,(136,100));canvas.save(folder/'runtime-images'/(pose+'.png'))
            report['results'].append({'pose':pose,'seconds':elapsed,'seed':seed,'prompt':prompt,
                'reference_sha256':digest(reference/(pose+'.png')),'input_reference_count':2,
                'effective_reference_dimensions':[[args.resolution,args.resolution]]*2,
                'raw_dimensions':list(result.size),'raw_sha256':digest(folder/'raw'/(pose+'.png')),
                'peak_allocated_mib':torch.cuda.max_memory_allocated()/2**20,
                'peak_reserved_mib':torch.cuda.max_memory_reserved()/2**20,
                'step_elapsed_seconds':step_times,'protected_pixels_unchanged':True,
                'export_mask':'lower_extension' if pose=='ah' else 'base_ellipse'})
            report['status']='partial';save_json(folder/'report.json',report)
            print(f'{pose} saved: {elapsed:.2f}s, peak {report["results"][-1]["peak_allocated_mib"]:.0f} MiB',flush=True)
        contact_sheet(folder,source,args.poses,reference)
        if set(args.poses)==set(POSE_DESCRIPTION):
            manifest={'schema_version':2,'avatar':args.avatar,'pose_profile':'expanded13',
                'generator':'native Qwen-Image-2.1 / Diffusers','model':report['model'],
                'status':'Complete candidate library; full audio/idle validation and visual review follow',
                'normalization':'512 reference canvas, mouth_crop [136,100,256,256]',
                'source_sha256':report['source_sha256'],'generation_report':'../report.json',
                'images':{p: {'file':p+'.png','sha256':digest(folder/'runtime-images'/(p+'.png'))}
                          for p in ['rest',*POSE_DESCRIPTION]},
                'protected_pixels_unchanged':True}
            save_json(folder/'runtime-images/manifest.json',manifest)
            report['status']='complete_library_candidate'
            report['integration_status']='All 13 images and expanded13 manifest present; validation still required'
        else:report['status']='pilot_complete_needs_visual_review'
    except Exception as exc:
        report['status']='error';report['error']=f'{type(exc).__name__}: {exc}'
        raise
    finally:
        report['memory_monitor']=probe.stop();report['total_worker_seconds']=time.perf_counter()-begin
        save_json(folder/'report.json',report)
    print('Pilot ready: '+str(folder/'contact-sheet.png'),flush=True)


if __name__=='__main__':main()
