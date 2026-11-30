"""Render the elder fox opening, with a written title page and original guitar."""
import argparse
import math
import os
from pathlib import Path
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from scipy import signal
from scipy.io import wavfile

from .cozy_burrow_intro import ART, FPS, H, Opening, RATE, RECORD_CUE, SIZE, W, camera, gain_alpha, smooth, write_wav
from .elder_fox_test import WalkTest


SECONDS = 34
VOICE_CUE = 1.1
GUITAR_CUE = 11.8


def string_note(pitch, velocity, rng):
    """Generate one fresh pluck with string harmonics and a short finger transient."""
    t = np.arange(round(3.7*RATE))/RATE
    f = 440*2**((pitch-69)/12)
    near = rng.uniform(.17,.235)
    note = np.zeros_like(t)
    for h in range(1, 19):
        if f*h > 5200:
            break
        amp = math.sin(math.pi*h*near) / h**1.52
        decay = 1.15 / (1+.245*(h-1))
        stiff = math.sqrt(1+.000035*h*h)
        note += amp*np.sin(2*np.pi*f*h*stiff*t)*np.exp(-t/decay)
    transient = rng.normal(0,.011,len(t))*np.exp(-t/.012)
    note = (note+transient)*np.minimum(1,t/.0075)*np.minimum(1,(3.7-t)/.35)
    return note*velocity


def guitar_bed():
    rng = np.random.default_rng(124)
    length = 48
    bed = np.zeros((length*RATE,2))
    chords = [(50,57,62,66,64,57), (47,54,59,62,66,54), (43,50,55,59,62,50),
              (45,52,57,62,64,52), (50,57,62,66,69,57), (47,54,59,66,64,54),
              (43,50,55,59,62,50), (45,52,57,62,61,52), (50,57,62,66,64,57)]
    for i, chord in enumerate(chords):
        for j, (pitch, offset) in enumerate(zip(chord,(0,.84,1.49,2.29,3.09,3.93))):
            if i in (0,8) and j == 5:
                continue
            when = i*5.2 + offset + rng.uniform(-.023,.023)
            start = max(0,round(when*RATE))
            swell = (.81,.84,.91,.96,1,.95,.91,.83,.71)[i]
            velocity = (.143,.103,.085,.110,.091,.068)[j]*swell*rng.uniform(.91,1.08)
            pluck = string_note(pitch,velocity,rng)[:len(bed)-start]
            pan = .10 if j in (0,1,5) else -.10
            bed[start:start+len(pluck)] += pluck[:,None]*np.array([1+pan,1-pan])
    room = bed.copy()
    for delay, level, channel in ((.044,.11,1),(.071,.10,0),(.128,.055,1),(.166,.047,0)):
        n = round(delay*RATE)
        room[n:,channel] += level*bed[:-n,1-channel]
    lowpass = signal.butter(2,6100,fs=RATE,output="sos")
    room = signal.sosfilt(lowpass,room,axis=0)
    room[-RATE:] *= np.linspace(1,0,RATE)[:,None]
    return room


def soundtrack(voice_path, output):
    music = guitar_bed()
    write_wav(output/"guitar-bed.wav",music)
    r, raw = wavfile.read(voice_path)
    voice = signal.resample_poly(raw.astype(float)/32768,RATE,r)
    start = round(VOICE_CUE*RATE)
    voice_end = (start+len(voice))/RATE
    if voice_end >= SECONDS:
        raise ValueError("Welcome narration extends past the opening")
    t = np.arange(SECONDS*RATE)/RATE
    rng = np.random.default_rng(137)
    tone = signal.butter(2,(85,415),btype="bandpass",fs=RATE,output="sos")
    air = signal.sosfilt(tone,rng.normal(size=len(t)))
    room = air*.013*np.minimum(1,t/.7)*np.clip((33.5-t)/6,0,1)
    mix = np.column_stack((room,room))
    music_start = round(GUITAR_CUE*RATE)
    music_time = t[music_start:]
    level = (.44+.34*np.clip((music_time-voice_end+.15)/1.7,0,1))
    mix[music_start:] += music[:len(music_time)]*level[:,None]
    cue = np.arange(round(.05*RATE))/RATE
    contact = .010*np.sin(2*np.pi*510*cue)*np.exp(-cue/.010)*np.minimum(1,cue/.004)
    contact_at = music_start-round(.08*RATE)
    mix[contact_at:contact_at+len(cue)] += contact[:,None]
    mix[start:start+len(voice)] += .94*voice[:,None]
    write_wav(output/"opening-mix.wav",mix)


class ElderOpening:
    def __init__(self):
        self.original = Opening()
        self.walk = WalkTest()
        self.seated = ImageOps.fit(Image.open(ART/"elder-read.png").convert("RGBA"),SIZE,Image.Resampling.LANCZOS)
        self.book_text = Image.new("RGBA",SIZE)
        draw = ImageDraw.Draw(self.book_text)
        fonts = Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"
        heading = ImageFont.truetype(str(fonts/"VIVALDII.TTF"),73)
        hand = ImageFont.truetype(str(fonts/"FRSCRIPT.TTF"),43)
        ink = (86,46,29,224)
        draw.text((188,137),"Chapter One",font=heading,fill=ink)
        draw.line((196,224,513,224),fill=(127,78,42,138),width=2)
        left = ("Once upon a time,", "beyond a quiet lake,", "an amber window burned", "long after dusk.")
        right = ("A little light can wait", "a very long time", "for the right person", "to come along.")
        for x, y, lines in ((188,260,left),(707,240,right)):
            for index,line in enumerate(lines):
                draw.text((x,y+index*58),line,font=hand,fill=ink)
        self.illustration = self.original.art["story"].resize((1000,563),Image.Resampling.LANCZOS)
        mask = Image.new("L",self.illustration.size)
        ImageDraw.Draw(mask).rounded_rectangle((40,35,959,527),radius=81,fill=255)
        self.illustration.putalpha(mask.filter(ImageFilter.GaussianBlur(47)))

    def seated_fox(self,t):
        frame = self.seated.copy()
        self.original.firelight(frame,t)
        self.original.air(frame,t)
        # The curled cub's breathing is a local deformation, preserving the fire and furniture.
        bounds = (693,519,831,590)
        cub = frame.crop(bounds)
        mask = Image.new("L",cub.size)
        ImageDraw.Draw(mask).ellipse((8,6,cub.width-8,cub.height-6),fill=155)
        rise = round(1+1.3*math.sin(t*1.86))
        frame.paste(cub,(bounds[0],bounds[1]-rise),mask.filter(ImageFilter.GaussianBlur(10)))
        relax = smooth((t-15.65)/5.6)
        push = smooth((t-21.3)/3.5)
        return camera(frame,1.32-.23*relax+.17*push,.57+.090*push,.58-.035*push)

    def page(self,t):
        frame = self.original.art["book"].copy()
        appeared = smooth((t-27.9)/2.2)
        frame.alpha_composite(gain_alpha(self.book_text,1-appeared))
        if appeared:
            frame.alpha_composite(gain_alpha(self.illustration,appeared),(140,74))
        zoom = smooth((t-27.45)/4.4)
        return camera(frame,1+1.05*zoom,.50,.492)

    def frame(self,t):
        if t < 5.98:
            frame = self.walk.frame(t).convert("RGBA")
            alpha = smooth((t-.12)/1.36)*(1-smooth((t-2.9)/1.32))
            frame.alpha_composite(gain_alpha(self.original.title,alpha))
        elif t < 9.7:
            frame = self.walk.interior.copy()
            travel = (t-5.47)*103
            self.walk.actor(frame,226+travel,516,.21,travel+558,1-.7*smooth((t-5.47)/.49))
            self.original.firelight(frame,t)
            frame = camera(frame,1.17,.44+.064*smooth((t-6)/3.7),.55)
        elif t < 15.65:
            frame = self.original.record(t+RECORD_CUE-GUITAR_CUE)
        elif t < 24.72:
            frame = self.seated_fox(t)
        elif t < 31.03:
            frame = self.page(t)
        elif t < 32.18:
            frame = Image.blend(self.page(t),self.original.story(t),smooth((t-31.03)/1.15))
        else:
            frame = self.original.story(t)
        return frame.convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    soundtrack(args.voice,args.out)
    intro = ElderOpening()
    partial = args.out/"cozy-burrow-intro-v2.partial.mp4"
    command = [imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-hide_banner","-loglevel","error","-y",
               "-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}","-r",str(FPS),"-i","-",
               "-i",str(args.out/"opening-mix.wav"),"-c:v","libx264","-threads","4","-preset","fast","-crf","17",
               "-pix_fmt","yuv420p","-c:a","aac","-b:a","192k","-movflags","+faststart","-shortest",str(partial)]
    with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
        for index in range(SECONDS*FPS):
            encoder.stdin.write(intro.frame(index/FPS).tobytes())
            if index % (FPS*8) == 0:
                print(f"Rendered {index/FPS:.0f}/{SECONDS} seconds",flush=True)
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg could not encode the elder fox opening")
    partial.replace(args.out/"cozy-burrow-intro-v2.mp4")


if __name__ == "__main__":
    main()
