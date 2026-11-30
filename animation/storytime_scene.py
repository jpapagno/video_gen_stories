"""Render a single illustrated storytime shot. Coordinates refer to a 768x432 layout."""
import argparse
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from imageio_ffmpeg import get_ffmpeg_exe

from animation.storytime_page_turn import FPS, smooth

SCALE = 2
SIZE = (768 * SCALE, 432 * SCALE)


def gesture(t, start, peak, end):
    return smooth((t-start)/(peak-start)) * (1-smooth((t-peak)/(end-peak)))


def warp(scene, still, box, fields):
    # Sample a smooth displacement at mesh vertices, locking all four borders.
    l, t, r, b = box
    xs = np.linspace(l, r, math.ceil((r-l)/5)+1)
    ys = np.linspace(t, b, math.ceil((b-t)/5)+1)
    x, y = np.meshgrid(xs, ys)
    dx, dy = np.zeros_like(x), np.zeros_like(y)
    for cx, cy, rx, ry, horizontal, vertical in fields:
        w = np.exp(-((x-cx)/rx)**2 - ((y-cy)/ry)**2)
        dx += horizontal*w
        dy += vertical*w
    taper = np.clip(np.minimum(x-l,r-x)/7,0,1)*np.clip(np.minimum(y-t,b-y)/7,0,1)
    px = np.rint((x-l)*SCALE)
    py = np.rint((y-t)*SCALE)
    pts = np.stack((px-dx*taper*SCALE, py-dy*taper*SCALE),axis=-1)
    mesh = []
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            rect = (int(px[j,i]),int(py[j,i]),int(px[j+1,i+1]),int(py[j+1,i+1]))
            mesh.append((rect,tuple(pts[[j,j+1,j+1,j],[i,i,i+1,i+1]].ravel())))
    rect = tuple(v*SCALE for v in box)
    crop = still.crop(rect)
    scene.paste(crop.transform(crop.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC),rect)


def page_rim(u, p):
    # Integrate the tangent along the sheet so the free edge curls before
    # the gutter moves, without changing the length of the paper.
    angle = math.pi * (p + .16 * math.sin(math.pi*p) * (2*u-1))
    angles = (angle[1:] + angle[:-1]) / 2
    dx = np.diff(u) * np.cos(angles)
    x = 334 + np.r_[0, np.cumsum(105*dx)]
    lift = np.r_[0, np.cumsum(47*np.diff(u)*np.sin(angles))]
    y = 221 - lift - 45*u**.65 * (1+np.cos(angle))/2
    y -= 16*(1-(1-u)**3) * (1-np.cos(angle))/2
    return x, y


def exposed_edge(x):
    # Silhouette of the two stationary page blocks in the reference.
    return np.interp(x, [223,229,248,280,303,316,326,334,340,350,364,388,415,439,449],
                     [211,205,205,206,207,210,214,221,211,204,197,190,183,176,178])


def draw_leaf(scene, u, p):
    x, y = page_rim(u,p)
    # A real leaf extends down behind the covers. Clip each column to
    # the book silhouette so the upper edge can never float free.
    bottom = np.maximum(y,exposed_edge(x)+1)
    draw = ImageDraw.Draw(scene)
    for i in range(len(u)-1):
        a,b = i,i+1
        if max(bottom[a]-y[a],bottom[b]-y[b]) < .15:
            continue
        def at(k,depth):
            return (round(x[k]*SCALE),round(min(y[k]+depth,bottom[k])*SCALE))
        bend = math.sin(math.pi*p)
        shade = 13*bend*math.cos(math.pi*(u[a]+p)) - 9*(1-u[a])**3
        color = tuple(round(c+shade) for c in (208,173,124))
        draw.polygon([at(a,0),at(b,0),at(b,100),at(a,100)],fill=color)
        for row in range(6,65,4):
            if row >= min(bottom[a]-y[a],bottom[b]-y[b]):
                break
            if .12<u[a]<.88 and math.sin(110*u[a]+row)>.05:
                draw.line([at(a,row),at(b,row)], fill=tuple(c-22 for c in color))
    draw.line([(round(a*SCALE),round(b*SCALE)) for a,b in zip(x,y)],
              fill=(229,194,143),width=1)


def render(source,output):
    still = Image.open(source).convert("RGB").resize(SIZE,Image.Resampling.LANCZOS)
    cmd = [get_ffmpeg_exe(),"-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24",
           "-s",f"{SIZE[0]}x{SIZE[1]}","-r",str(FPS),"-i","-","-c:v","libx264",
           "-crf","16","-pix_fmt","yuv420p","-movflags","+faststart",str(output)]
    y,x = np.mgrid[:300*SCALE,:205*SCALE]/SCALE
    glow = (np.exp(-((x-84)/48)**2-((y-207)/54)**2)*.065+
            np.exp(-((x-84)/7)**2-((y-211)/13)**2)*.17)[:,:,None]*np.array([56,33,9])
    # Preserve the foreground fingertips at the first instant of the peel.
    mask = Image.new("L",SIZE)
    ImageDraw.Draw(mask).polygon([(int(x*SCALE),int(y*SCALE)) for x,y in
        [(389,180),(394,161),(417,147),(434,150),(451,157),(454,166),
         (452,177),(447,178),(443,175),(439,178),(436,174),(430,174),(416,177)]],fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(.8))
    # The uncovered background here is the dark wooden shelf behind the paw.
    shelf = still.crop((455*SCALE,148*SCALE,480*SCALE,181*SCALE))
    plate = still.copy()
    plate.paste(shelf.resize((72*SCALE,39*SCALE)),(385*SCALE,143*SCALE))
    with subprocess.Popen(cmd,stdin=subprocess.PIPE) as encoder:
        for n in range(FPS*10):
            t = n/FPS
            scene = still.copy()
            nod = gesture(t,.45,2.15,3.9)+.45*gesture(t,6.1,7.3,9)
            warp(scene,still,(180,0,365,176),[(287,118,58,50,-1.5*nod,2.6*nod)])
            u = np.linspace(0,1,111)
            p = smooth((t-2.55)/2.85)
            p -= .012*gesture(t,5.4,5.55,5.85)
            # One shared corner trajectory controls both finger and sheet
            # until release. Relax the wrist independently after that.
            release = 3.08
            hold = smooth((min(t,release)-2.55)/2.85)
            px,py = page_rim(u,hold)
            relax = 1-smooth((t-release)/1.05)
            dx,dy = (px[-1]-439)*relax,(py[-1]-176)*relax
            if p>0:
                draw_leaf(scene,u,p)
            if abs(dx)+abs(dy)>.001:
                paw = still.copy()
                field = [(439+dx,176+dy,40,26,dx,dy)]
                warp(paw,still,(368,127,472,198),field)
                shifted = mask.copy()
                warp(shifted,mask,(368,127,472,198),field)
                scene.paste(plate,(0,0),mask)
                draw_leaf(scene,u,p)
                scene.paste(paw,(0,0),shifted)
            ear = gesture(t,1.05,1.34,1.99)
            chin = gesture(t,3.1,4.25,6.05)
            warp(scene,still,(505,148,601,250),[(546,164,11,19,3.5*ear,1.5*ear),
                 (529,204,34,34,-1.2*chin,-3.1*chin)])
            lean = gesture(t,3.85,5.16,7.15)
            warp(scene,still,(438,251,539,355),[(480,302,36,33,-4.4*lean,-2.4*lean)])
            tuck = gesture(t,5.35,7.35,9.35)
            warp(scene,still,(569,248,668,345),[(613,305,33,30,-1.5*tuck,3.6*tuck)])
            warp(scene,still,(570,330,724,390),[(604,357,28,17,3.8*tuck,-1.8*tuck)])
            drift = math.sin(t*.46)
            warp(scene,still,(627,51,745,144),[(668,108,25,20,1.9*drift,-.6*drift)])
            flicker = .56*math.sin(3.7*t)+.32*math.sin(6.3*t)+.12*math.sin(8.9*t)
            box=(0,0,205*SCALE,300*SCALE)
            scene.paste(Image.fromarray(np.clip(np.asarray(scene.crop(box))+glow*flicker,0,255).astype("uint8")),box)
            encoder.stdin.write(scene.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("Storytime encoding failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    render(args.source,args.output)
