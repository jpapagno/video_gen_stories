"""Render the elder fox's continuous room action, arriving kits, and page turn."""
import argparse
import math
from pathlib import Path
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
from scipy import signal
from scipy.io import wavfile

from .cozy_burrow_intro import ART, FPS, H, RATE, SIZE, W, camera, gain_alpha, smooth, write_wav
from .cozy_burrow_v2 import ElderOpening, guitar_bed
from .elder_fox_test import SCALE, layer, pose_leg, triangle


SECONDS = 43
MUSIC_CUE = 12.93
PAGE_CUE = 32.1
STORY_CUE = 30.55
KIT_FRONT = [(984,534,173,0),(970,664,137,.15),(941,795,113,.62),(973,932,105,1)]
KIT_HIND = [(567,544,166,0),(568,671,157,.24),(491,808,115,.67),(479,932,92,1)]
KIT_BODY = [(0,0),(1535,0),(1535,676),(1210,665),(1004,655),(904,704),
            (747,709),(647,714),(567,713),(441,752),(330,815),(0,844)]
KIT_FRONT_MASK = [(874,634),(937,571),(1042,607),(1034,726),(1001,835),(1017,889),
                  (1028,923),(943,925),(887,902),(866,833),(882,769)]
KIT_HIND_MASK = [(424,739),(477,658),(559,587),(641,607),(653,680),(604,750),
                 (541,798),(512,857),(549,876),(558,913),(513,924),(442,919),
                 (410,883),(415,822)]
REST_KITS = [
    [(390,545),(399,504),(423,468),(448,454),(460,421),(458,393),(469,391),
     (478,402),(479,381),(486,381),(506,407),(526,413),(541,421),(542,430),
     (527,441),(520,462),(518,497),(516,522),(529,538),(525,561),(499,568),
     (456,574),(419,570),(399,563)],
    [(519,524),(527,497),(550,482),(576,475),(591,479),(587,466),(596,465),
     (618,480),(631,447),(640,452),(649,488),(661,500),(670,516),(659,529),(625,536),(559,535)],
    [(687,551),(694,527),(712,507),(719,488),(734,489),(751,499),(788,492),
     (820,497),(846,520),(851,550),(837,571),(804,582),(759,584),(720,580),(693,566)],
]


def crop_patch(image, polygon, feather=3):
    bounds = (min(x for x,y in polygon)-6,min(y for x,y in polygon)-6,
              max(x for x,y in polygon)+7,max(y for x,y in polygon)+7)
    paint = image.crop(bounds)
    mask = Image.new("L",paint.size)
    ImageDraw.Draw(mask).polygon([(x-bounds[0],y-bounds[1]) for x,y in polygon],fill=255)
    paint.putalpha(mask.filter(ImageFilter.GaussianBlur(feather)))
    return paint,bounds[:2]


class Kit:
    def __init__(self):
        fox = Image.open(ART/"fox-kit.png").convert("RGBA")
        fox.putalpha(fox.getchannel("A").point(lambda x: 0 if x < 23 else x))
        self.body = layer(fox,KIT_BODY,13)
        self.front = layer(fox,KIT_FRONT_MASK,6)
        self.hind = layer(fox,KIT_HIND_MASK,6)
        self.far_front = ImageEnhance.Brightness(self.front).enhance(.68)
        self.far_hind = ImageEnhance.Brightness(self.hind).enhance(.68)

    def running_pose(self, distance, direction, size, settle):
        canvas = Image.new("RGBA",self.body.size)
        drop = 6*math.cos(distance/3.5) + 22*settle
        for far,hind,phase in ((True,True,.5),(True,False,.77),(False,True,0),(False,False,.27)):
            if not far and hind:
                canvas.alpha_composite(self.body,(0,round(drop*SCALE)))
            rest = KIT_HIND if hind else KIT_FRONT
            tex = (self.far_hind if hind else self.far_front) if far else (self.hind if hind else self.front)
            step = (distance/33+phase)%1
            swing = max(0,(step-.63)/.37)
            offset = (0.315-step if step < .63 else .63*(smooth(swing)-.5))*33/size
            lift = 102*math.sin(math.pi*swing)
            pose_leg(canvas,tex,rest,offset,lift,drop,0,far,hind)
        if direction < 0:
            canvas = canvas.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        return canvas.resize((round(canvas.width*size/SCALE),round(canvas.height*size/SCALE)),Image.Resampling.LANCZOS)


class LivingBurrow(ElderOpening):
    def __init__(self):
        super().__init__()
        self.empty_quilt = self.walk.plate("elder-seated-empty")
        self.kit = Kit()
        self.resting = [crop_patch(self.seated,poly) for poly in REST_KITS]
        self.elder_head = crop_patch(self.empty_quilt,[(861,178),(875,130),(895,102),(933,96),
              (961,124),(988,154),(1003,191),(994,229),(973,239),(932,235),(885,226)])
        self.paw = crop_patch(self.original.art["record"],[(831,247),(858,187),(908,149),(941,97),
                (974,-4),(1280,-4),(1280,165),(1195,167),(1129,183),(1055,161),(1017,165),
                (956,193),(920,211),(880,248),(862,262)],feather=13)
        self.page_texture = self.original.art["book"].crop((656,49,1160,633)).resize((520,585),Image.Resampling.LANCZOS)

    def add_kit(self,frame,t,index,arrive,land,x0,x1,y0,y1,scale):
        if t < arrive:
            return
        travel = min(1,(t-arrive)/(land-arrive))
        stopping = smooth((travel-.79)/.21)
        progress = travel + .18 * math.sin(math.pi*travel) * (1-travel)
        x = x0+(x1-x0)*progress
        y = y0+(y1-y0)*progress+5*math.sin(math.pi*travel)
        dissolve = smooth((t-land+.27)/.6)
        if dissolve < 1:
            size = scale*(1-.09*stopping)
            image = self.kit.running_pose(abs(x-x0),1 if x1>x0 else -1,size,stopping)
            shadow = Image.new("RGBA",SIZE)
            ImageDraw.Draw(shadow).ellipse((x-59,y-6,x+52,y+6),fill=(38,15,25,round(98*(1-dissolve))))
            frame.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(5)))
            frame.alpha_composite(gain_alpha(image,1-dissolve),(round(x-.51*image.width),round(y-925*size)))
        if dissolve:
            image,(x,y) = self.resting[index]
            phase = (t-land)*(1.55+index*.23)
            rise = round((.8+.55*index)*math.sin(phase))
            tip = math.sin(phase*.78)*(.75 if index==0 else .36)
            image = image.rotate(tip,Image.Resampling.BICUBIC,center=(image.width*.62,image.height*.72))
            frame.alpha_composite(gain_alpha(image,dissolve),(x,y-rise))

    def hearth(self,frame,t):
        self.original.firelight(frame,t)
        self.original.air(frame,t)
        flame = frame.crop((144,293,291,419))
        mask = Image.new("L",flame.size)
        ImageDraw.Draw(mask).ellipse((12,11,132,123),fill=121)
        dx = round(2.4*math.sin(t*5.8)+1.2*math.sin(t*8.1))
        dy = round(1.7*math.sin(t*7.2))
        frame.paste(flame,(144+dx,293+dy),mask.filter(ImageFilter.GaussianBlur(9)))

    def record_close(self,t):
        # Match the prior close-up, with the reaching paw coming down as the needle meets the record.
        base = self.original.art["record"].copy()
        index = max(0,t-MUSIC_CUE)
        if index:
            label = self.original.label_circle.rotate(-index*200,Image.Resampling.BICUBIC)
            label = label.resize(self.original.record_label.size,Image.Resampling.BICUBIC)
            base.paste(label,(357,287),self.original.label_mask)
        paw,(x,y) = self.paw
        reach = smooth((t-11.27)/1.61)
        withdraw = smooth((t-13.47)/1.21)
        base.alpha_composite(gain_alpha(paw,.65),(round(x+12*(1-reach)+17*withdraw),round(y-14*(1-reach)-11*withdraw)))
        zoom = 1.03+.093*smooth((t-11.25)/1.62)-.052*smooth((t-13.3)/1.7)
        return camera(base,zoom,.50,.51)

    def room_walk(self,t):
        frame = self.walk.interior.copy()
        if t < 11.25:
            p = smooth((t-6)/4.4)
            approach = min(1,(t-5.98)/4.15)
            step = 53+179*approach
            reach = smooth((t-9.57)/1.52)
            self.walk.actor(frame,279+179*approach,516,.21,611+step-53,.05,rear=38*reach,reach=reach)
            self.hearth(frame,t)
            return camera(frame,1.17+.65*p,.44-.005*p,.55-.107*p)
        progress = min(1,(t-15.02)/5.95)
        travel = 385*progress
        reach = 1-smooth((t-15.02)/.81)
        up = smooth((t-20.19)/1.07)
        self.walk.actor(frame,458+travel,516-80*up,.21,790+travel,.05,rear=36*reach+14*up,reach=reach)
        self.hearth(frame,t)
        wide = smooth((t-15.02)/1.75)
        return camera(frame,1.82-.57*wide+.06*up,.433+.22*progress,.443+.079*wide)

    def sitting(self,t):
        frame = self.empty_quilt.copy()
        self.hearth(frame,t)
        elder,(x,y) = self.elder_head
        nod = 1.18*math.sin((t-21)*1.33)+.85*math.sin((t-22)*.73)
        elder = elder.rotate(nod,Image.Resampling.BICUBIC,center=(elder.width*.61,elder.height*.78))
        frame.alpha_composite(elder,(x,y+round(math.sin(t*1.69))))
        self.add_kit(frame,t,0,22.02,25.5,30,476,562,557,.098)
        self.add_kit(frame,t,1,23.76,27.84,1255,596,609,524,.082)
        self.add_kit(frame,t,2,25.4,30.3,39,773,617,572,.088)
        settle = smooth((t-21.16)/1.82)
        gather = smooth((t-23)/4.6)
        closer = smooth((t-30.2)/2)
        return camera(frame,1.31-.18*gather+.52*closer,.65-.10*gather+.18*closer,.522+.01*settle-.066*closer)

    def turn_page(self,t):
        frame = self.original.art["book"].copy()
        progress = smooth((t-PAGE_CUE)/2.32)
        ink = smooth((t-(PAGE_CUE+1.32))/.94)*(1-smooth((t-38.15)/2.4))
        frame.alpha_composite(gain_alpha(self.book_text,ink))
        if 0 < progress < 1:
            angle = math.pi*progress
            fold = math.sin(angle)
            sheet = ImageEnhance.Brightness(self.page_texture).enhance(1-.16*fold)
            shadow = Image.new("RGBA",SIZE)
            x = 644+501*math.cos(angle)
            ImageDraw.Draw(shadow).polygon([(640,47),(x+41,74),(x+45,626),(642,647)],fill=(74,37,18,round(39*fold)))
            frame.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(13)))
            points = []
            for u in np.linspace(0,1,17):
                # Curl the free edge toward camera before laying the sheet across the spine.
                xp = 640+u*(525*math.cos(angle)+62*fold)-35*u*(1-u)*fold
                top = 41+23*u-70*u*fold
                bottom = 650-32*u-54*u*fold
                points.append((xp,top,bottom))
            for i in range(len(points)-1):
                a,top,bottom = points[i]
                b,top_b,bottom_b = points[i+1]
                source = np.array([(i*32.4,0),((i+1)*32.4,0),(i*32.4,584),((i+1)*32.4,584)])
                posed = np.array([(a,top),(b,top_b),(a,bottom),(b,bottom_b)])
                if abs(a-b) < .35:
                    continue
                triangle(frame,sheet,source[[0,1,2]],posed[[0,1,2]])
                triangle(frame,sheet,source[[1,3,2]],posed[[1,3,2]])
        appear = smooth((t-38.15)/2.43)
        if appear:
            frame.alpha_composite(gain_alpha(self.illustration,appear),(140,74))
        return camera(frame,1+.06*progress+.97*smooth((t-38.55)/2.28),.5,.492)

    def frame(self,t):
        if t < 5.98:
            return super().frame(t)
        if t < 11.07:
            frame = self.room_walk(t)
        elif t < 11.43:
            frame = Image.blend(self.room_walk(min(t,11.249)),self.record_close(t),smooth((t-11.07)/.36))
        elif t < 14.80:
            frame = self.record_close(t)
        elif t < 15.25:
            frame = Image.blend(self.record_close(t),self.room_walk(max(t,15.02)),smooth((t-14.8)/.45))
        elif t < 20.98:
            frame = self.room_walk(t)
        elif t < 21.56:
            frame = Image.blend(self.room_walk(min(t,21.23)),self.sitting(t),smooth((t-20.98)/.58))
        elif t < PAGE_CUE:
            frame = self.sitting(t)
        elif t < 40.27:
            frame = self.turn_page(t)
        elif t < 41.16:
            frame = Image.blend(self.turn_page(t),self.original.story(t),smooth((t-40.27)/.89))
        else:
            frame = self.original.story(t)
        return frame.convert("RGB")


def room_audio():
    t = np.arange(SECONDS*RATE)/RATE
    rng = np.random.default_rng(137)
    tone = signal.butter(2,(85,415),btype="bandpass",fs=RATE,output="sos")
    air = signal.sosfilt(tone,rng.normal(size=len(t)))
    room = air*.016*np.minimum(1,t/.7)*np.clip((42-t)/4,0,1)
    effects = []
    for seconds, amount in ((.105,.028),(.8,.019)):
        phase = np.linspace(0,1,round(seconds*RATE),endpoint=False)
        paper = signal.sosfilt(signal.butter(2,(380,2400),btype="bandpass",fs=RATE,output="sos"),rng.normal(size=len(phase)))
        effects.append(amount*np.sin(np.pi*phase)**2*paper)
    return room, effects


def render_music(welcome, chapter, output):
    music = guitar_bed()
    write_wav(output/"guitar-bed.wav",music)
    t = np.arange(SECONDS*RATE)/RATE
    room, effects = room_audio()
    mix = np.column_stack((room,room))
    start = round(MUSIC_CUE*RATE)
    guitar_time = t[start:]
    chapter_rate, chapter_audio = wavfile.read(chapter)
    story_end = STORY_CUE+len(chapter_audio)/chapter_rate
    duck = np.clip((guitar_time-STORY_CUE+.35)/.65,0,1)*np.clip((story_end+.5-guitar_time)/.95,0,1)
    mix[start:] += music[:len(guitar_time)] * (.79-.39*duck[:,None])
    for (rate,raw), when in ((wavfile.read(welcome),1.1),((chapter_rate,chapter_audio),STORY_CUE)):
        voice = signal.resample_poly(raw.astype(float)/32768,RATE,rate)
        begin = round(when*RATE)
        if begin+len(voice) > len(mix):
            raise ValueError("Narration exceeds the opening")
        mix[begin:begin+len(voice)] += voice[:,None]*.94
    for when, sound in zip((MUSIC_CUE-.08,PAGE_CUE+.52),effects):
        begin = round(when*RATE)
        mix[begin:begin+len(sound)] += sound[:,None]
    write_wav(output/"opening-mix.wav",mix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--welcome",type=Path,required=True)
    parser.add_argument("--chapter",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    render_music(args.welcome,args.chapter,args.out)
    scene = LivingBurrow()
    partial = args.out/"cozy-burrow-intro-v3.partial.mp4"
    command = [imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-y","-f","rawvideo","-pix_fmt","rgb24",
               "-s",f"{W}x{H}","-r",str(FPS),"-i","-","-i",str(args.out/"opening-mix.wav"),
               "-c:v","libx264","-threads","4","-preset","fast","-crf","17","-pix_fmt","yuv420p",
               "-c:a","aac","-b:a","192k","-movflags","+faststart","-shortest",str(partial)]
    with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
        for i in range(SECONDS*FPS):
            encoder.stdin.write(scene.frame(i/FPS).tobytes())
            if i % (FPS*8) == 0:
                print(f"Rendered {i/FPS:.0f}/{SECONDS} seconds",flush=True)
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg could not encode the opening")
    partial.replace(args.out/"cozy-burrow-intro-v3.mp4")


if __name__ == "__main__":
    main()
