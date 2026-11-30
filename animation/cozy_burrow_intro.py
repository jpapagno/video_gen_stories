"""Render the illustrated Cozy Burrow Stories opening and original music bed."""
import argparse
import math
import os
from pathlib import Path
import random
import subprocess
import wave

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from scipy import signal
from scipy.io import wavfile


ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "assets/cozy-burrow"
SIZE = W, H = 1280, 720
FPS = 24
SECONDS = 34
RATE = 48000
RECORD_CUE = 14.8
VOICE_CUE = 20.35


def smooth(value):
    value = min(1, max(0, value))
    return value * value * (3 - 2 * value)


def camera(image, zoom, x=.5, y=.5):
    width, height = W / zoom, H / zoom
    left = min(W - width, max(0, x * W - width / 2))
    top = min(H - height, max(0, y * H - height / 2))
    return image.transform(SIZE, Image.Transform.EXTENT, (left, top, left+width, top+height),
                           Image.Resampling.BICUBIC)


def tinted_glow(x, y, width, height, color):
    mask = Image.new("L", SIZE)
    ImageDraw.Draw(mask).ellipse((x-width, y-height, x+width, y+height), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(min(width, height) * .56))
    light = Image.new("RGBA", SIZE, color)
    light.putalpha(mask)
    return light


def gain_alpha(image, gain):
    overlay = image.copy()
    overlay.putalpha(image.getchannel("A").point([round(level*gain) for level in range(256)]))
    return overlay


def note(midi, duration):
    t = np.arange(round(duration * RATE)) / RATE
    f = 440 * 2 ** ((midi - 69) / 12)
    attack = 1 - np.exp(-t / .011)
    body = np.sin(2*np.pi*f*t) * np.exp(-t/1.07)
    overtones = .17*np.sin(2*np.pi*f*2.003*t) * np.exp(-t/.43)
    tine = .07*np.sin(2*np.pi*f*3.91*t) * np.exp(-t/.14)
    tail = np.minimum(1, (duration-t) / .25)
    return attack * (body + overtones + tine) * tail


def music_bed():
    """Play an original four-note motif and sparse replies at a low register."""
    length = 32
    mono = np.zeros(length*RATE)
    melody = [(0,62), (1.08,66), (2.19,69), (3.55,64), (6.2,57), (8.35,64), (10.1,62),
              (12.7,59), (14.5,66), (16.8,64), (19.1,57), (21.1,62), (23.0,66),
              (25.1,69), (26.5,64), (28.7,57)]
    for i, (when, pitch) in enumerate(melody):
        start = round(when*RATE)
        tone = note(pitch, 3.1)
        mono[start:start+len(tone)] += (.130 if i < 4 else .087) * tone
    stereo = np.column_stack((mono.copy(), mono.copy()))
    for delay, level, channel in ((.063,.12,0), (.091,.15,1), (.174,.06,0), (.225,.07,1)):
        frames = round(delay*RATE)
        stereo[frames:,channel] += level * mono[:-frames]
    stereo[-RATE:] *= np.linspace(1,0,RATE)[:,None]
    return stereo


def write_wav(path, samples):
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(np.rint(np.clip(samples, -.999, .999) * 32767).astype("<i2").tobytes())


def soundtrack(voice_path, output):
    music = music_bed()
    write_wav(output / "record-bed.wav", music)
    input_rate, voice = wavfile.read(voice_path)
    voice = signal.resample_poly(voice.astype(float) / 32768, RATE, input_rate)
    start = round(VOICE_CUE*RATE)
    if start + len(voice) > SECONDS * RATE:
        raise ValueError("Welcome narration extends past the opening")
    t = np.arange(SECONDS*RATE) / RATE
    fade_in = np.minimum(1, t/.9)
    fade_out = np.minimum(1, (SECONDS-t)/.7)
    rng = np.random.default_rng(37)
    breeze = signal.sosfilt(signal.butter(2, (75, 570), btype="bandpass", fs=RATE, output="sos"), rng.normal(size=len(t)))
    hearth = signal.sosfilt(signal.butter(2, (90, 510), btype="bandpass", fs=RATE, output="sos"), rng.normal(size=len(t)))
    outside = np.clip((9.65-t)/2.55,0,1)
    inside = np.clip((t-8)/1.8,0,1) * np.clip((32-t)/5,0,1)
    room = fade_in * fade_out * (breeze*.014*outside + hearth*.016*inside)
    mix = np.column_stack((room.copy(),room.copy()))
    music_start = round(RECORD_CUE*RATE)
    music = music[:len(mix)-music_start]
    music_time = t[music_start:]
    ducking = 1 - .62*np.clip((music_time-VOICE_CUE+.75)/.85,0,1)
    mix[music_start:] += music * (ducking * fade_out[music_start:] * .7)[:,None]
    mix[start:start+len(voice)] += .92 * voice[:,None]
    # A very quiet felt-like cue marks the first contact with the record.
    click_start = round((RECORD_CUE-.13)*RATE)
    cue = np.arange(round(.085*RATE))/RATE
    tip = .011 * np.sin(2*np.pi*540*cue) * np.exp(-cue/.012) * np.minimum(1,cue/.004)
    mix[click_start:click_start+len(tip)] += tip[:,None]
    write_wav(output / "opening-mix.wav", mix)


class Opening:
    def __init__(self):
        self.art = {name: ImageOps.fit(Image.open(ART/f"{name}.png").convert("RGBA"), SIZE,
                                      Image.Resampling.LANCZOS)
                    for name in ("exterior", "interior", "read", "book", "record", "story")}
        sprite = Image.open(ART/"fox.png").convert("RGBA")
        sprite = sprite.crop(sprite.getchannel("A").getbbox())
        self.fox = sprite.resize((286, round(286*sprite.height/sprite.width)), Image.Resampling.LANCZOS)
        self.fire = tinted_glow(218, 384, 128, 118, (255, 147, 52))
        self.window = tinted_glow(863, 386, 127, 80, (255, 177, 85))
        self.title = Image.new("RGBA", SIZE)
        draw = ImageDraw.Draw(self.title)
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        main_font = ImageFont.truetype(str(fonts/"georgia.ttf"), 54)
        small_font = ImageFont.truetype(str(fonts/"georgia.ttf"), 17)
        for x, y, label, font in ((78,216,"Cozy Burrow",main_font), (83,282,"S T O R I E S",small_font)):
            draw.text((x+2,y+2),label,font=font,fill=(50,33,44,175))
            draw.text((x,y),label,font=font,fill=(255,229,178,240))
        rng = random.Random(61)
        self.motes = [(rng.uniform(75,1250),rng.uniform(125,545),rng.random()*7,rng.uniform(3,10))
                      for _ in range(21)]
        self.record_label = self.art["record"].crop((357,287,662,405))
        self.label_circle = self.record_label.resize((220,220),Image.Resampling.BICUBIC)
        self.label_mask = Image.new("L", self.record_label.size)
        ImageDraw.Draw(self.label_mask).ellipse((3,5,301,112),fill=250)
        self.label_mask = self.label_mask.filter(ImageFilter.GaussianBlur(2))

    def walking(self, image, x, y, scale, pace, opacity=1):
        w = round(self.fox.width*scale)
        h = round(self.fox.height*scale)
        sprite = self.fox.resize((w,h), Image.Resampling.BILINEAR)
        move = math.sin(pace)
        # Articulated motion stays in the paws. The torso keeps its painted silhouette.
        cut_y = round(h*.78)
        center_x = round(w*.69)
        feet = sprite.crop((0,cut_y,w,h))
        foot_height = h-cut_y
        feet = feet.transform((w,foot_height), Image.Transform.MESH, [
            ((0,0,center_x,foot_height),(0,0,2*move,foot_height,center_x-6*move,foot_height,center_x,0)),
            ((center_x,0,w,foot_height),(center_x,0,center_x-6*move,foot_height,w,foot_height,w,0)),
        ], Image.Resampling.BICUBIC)
        sprite.paste(feet,(0,cut_y))
        sprite = sprite.rotate(-1.65 * move, Image.Resampling.BICUBIC)
        ground = Image.new("RGBA", SIZE)
        ImageDraw.Draw(ground).ellipse((x-35*scale,y-9*scale,x+61*scale,y+6*scale),fill=(35,20,28,round(83*opacity)))
        image.alpha_composite(ground.filter(ImageFilter.GaussianBlur(5*scale)))
        image.alpha_composite(gain_alpha(sprite, opacity), (round(x-w*.63),round(y-h-3*abs(move))))

    def air(self, image, t, exterior=False):
        flecks = Image.new("RGBA", SIZE)
        draw = ImageDraw.Draw(flecks)
        for x, y, phase, speed in self.motes:
            drift = speed * (t % 9)
            x += 11 * math.sin(phase+t*.53)
            y -= drift*.29
            opacity = round((.5+.5*math.sin(phase+t*.71))**2*(37 if exterior else 31))
            radius = 1.1 + .38*abs(math.sin(phase))
            draw.ellipse((x-radius,y-radius,x+radius,y+radius), fill=(255,199,108,opacity))
        image.alpha_composite(flecks.filter(ImageFilter.GaussianBlur(.47)))

    def firelight(self, image, t):
        image.alpha_composite(gain_alpha(self.fire, .08 + .023*math.sin(4.2*t) + .018*math.sin(7.1*t)))
        sparks = Image.new("RGBA", SIZE)
        draw = ImageDraw.Draw(sparks)
        for index in range(7):
            phase = (t*.49+index*.173) % 1
            x = 208 + index*6 + 12*math.sin(phase*5+index)
            y = 418 - phase*112
            draw.ellipse((x-1.4,y-1.4,x+1.4,y+1.4),fill=(255,157,51,round(100*math.sin(math.pi*phase)**2)))
        image.alpha_composite(sparks.filter(ImageFilter.GaussianBlur(.62)))

    def exterior(self, t):
        frame = self.art["exterior"].copy()
        self.air(frame, t, exterior=True)
        frame.alpha_composite(gain_alpha(self.window,.06+.017*math.sin(3*t)))
        progress = smooth((t-.33)/7.5)
        self.walking(frame, 194+progress*734, 581-progress*141, .89-progress*.52,
                     t*5.35, 1-smooth((t-7.02)/.81))
        move = smooth((t-5.75)/3.15)
        frame = camera(frame, 1.01+t*.009+move*1.03, .5+.24*move, .50-.012*move)
        alpha = smooth((t-.18)/1.45)*(1-smooth((t-3.95)/1.42))
        frame.alpha_composite(gain_alpha(self.title,alpha))
        return frame

    def room(self, t, seated=False):
        frame = self.art["read" if seated else "interior"].copy()
        self.firelight(frame,t)
        self.air(frame,t)
        if seated:
            # A settling cub rises a few pixels on the inhale. Feathering retains the quilt edge.
            bounds = (332,534,535,640)
            cub = frame.crop(bounds)
            mask = Image.new("L",cub.size)
            ImageDraw.Draw(mask).ellipse((8,9,cub.width-9,cub.height-9),fill=153)
            mask = mask.filter(ImageFilter.GaussianBlur(11))
            frame.paste(cub,(bounds[0],bounds[1]-round(1.5+1.3*math.sin(t*1.9))),mask)
            push = smooth((t-17.1)/9)
            return camera(frame, 1.012+.18*push, .54+.12*push,.51+.025*push)
        p = smooth((t-8.29)/4.8)
        self.walking(frame, 148+344*p, 557-42*p, .73-.11*p, t*5.55,
                     smooth((t-8.13)/.55))
        return camera(frame,1.02+.12*p,.46+.022*p,.515)

    def record(self, t):
        frame = self.art["record"].copy()
        active = max(0,t-RECORD_CUE)
        if active:
            label = self.label_circle.rotate(-active*200,Image.Resampling.BICUBIC)
            label = label.resize(self.record_label.size,Image.Resampling.BICUBIC)
            frame.paste(label,(357,287),self.label_mask)
        progress = smooth((t-13.3)/4.0)
        return camera(frame,1+.103*progress,.50-.034*progress,.53)

    def open_book(self, t):
        frame = self.art["book"].copy()
        appear = smooth((t-25.7)/2.1)
        if appear:
            illustration = self.art["story"].resize((982,552),Image.Resampling.LANCZOS)
            stencil = Image.new("L",illustration.size)
            ImageDraw.Draw(stencil).rounded_rectangle((20,5,961,545),radius=74,fill=round(243*appear))
            stencil = stencil.filter(ImageFilter.GaussianBlur(45))
            illustration.putalpha(stencil)
            frame.alpha_composite(illustration,(148,79))
        z = smooth((t-25.0)/5.5)
        return camera(frame,1+z*.79,.50,.497)

    def story(self, t):
        frame = self.art["story"].copy()
        self.air(frame,t,exterior=True)
        return camera(frame,1.022+.007*max(0,t-29.55),.55,.48)

    def frame(self, t):
        beats = [(7.91,9.31,self.room), (12.99,13.56,self.record),
                 (16.75,17.4,lambda at: self.room(at, seated=True)),
                 (24.45,25.12,self.open_book), (29.09,30.48,self.story)]
        current = self.exterior
        for start, end, next_shot in beats:
            if t < start:
                break
            if t < end:
                return Image.blend(current(t),next_shot(t),smooth((t-start)/(end-start))).convert("RGB")
            current = next_shot
        return current(t).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    soundtrack(args.voice,args.out)
    scene = Opening()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    partial = args.out/"cozy-burrow-intro.partial.mp4"
    command = [ffmpeg,"-nostdin","-hide_banner","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24",
               "-s",f"{W}x{H}","-r",str(FPS),"-i","-","-i",str(args.out/"opening-mix.wav"),"-c:v","libx264",
               "-threads","4","-preset","fast","-crf","17","-pix_fmt","yuv420p","-c:a","aac","-b:a","192k",
               "-movflags","+faststart","-shortest",str(partial)]
    with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
        for frame in range(SECONDS*FPS):
            encoder.stdin.write(scene.frame(frame/FPS).tobytes())
            if frame % (FPS*8) == 0:
                print(f"Rendered {frame/FPS:.0f}/{SECONDS} seconds",flush=True)
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg could not encode the opening")
    partial.replace(args.out/"cozy-burrow-intro.mp4")


if __name__ == "__main__":
    main()
