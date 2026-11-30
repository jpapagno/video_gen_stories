"""Render the Cozy Burrow elder fox walk and doorway test."""
import argparse
import math
from pathlib import Path
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from .cozy_burrow_intro import ART, FPS, H, SIZE, W, camera, smooth


SCALE = .31
ANCHOR = np.array((1000., 826.))
FRONT = [(1247,299,103,0), (1243,411,123,.08), (1208,533,91,.26),
         (1211,662,77,.59), (1225,758,81,.88), (1250,846,95,1)]
HIND = [(745,223,144,0), (733,363,156,.09), (721,498,140,.26),
        (647,608,117,.47), (581,728,81,.74), (601,843,93,1)]
FRONT_MASK = [(1143,449),(1178,379),(1211,332),(1250,312),(1290,324),(1328,378),
              (1307,445),(1273,492),(1257,561),(1249,652),(1250,749),(1265,776),
              (1313,792),(1323,818),(1281,844),(1214,832),(1186,794),(1188,739),
              (1180,643),(1180,547)]
HIND_MASK = [(586,358),(622,269),(672,225),(731,221),(800,243),(867,294),(879,365),
             (841,421),(819,493),(768,551),(715,591),(662,621),(625,668),
             (601,731),(595,775),(633,782),(653,810),(644,834),(555,847),(525,812),
             (531,762),(550,686),(545,617),(561,576),(598,526),(604,464)]
BODY_MASK = [(596,248),(651,125),(1094,104),(1340,105),(1425,337),(1346,426),
             (1317,459),(1253,481),(1173,463),(1022,477),(922,458),(873,438),
             (841,431),(807,467),(745,478),(656,489),(610,449),(591,405)]
TAIL_MASK = [(-10,174),(565,166),(671,204),(689,307),(624,383),(573,479),(437,535),
             (-10,575)]
HEAD_MASK = [(1269,152),(1460,19),(1773,15),(1773,437),(1473,453),(1341,470),
             (1285,438),(1302,368),(1292,261)]


def layer(image, polygon, feather=8):
    # Paint the alpha mask first, then shrink it with the illustration.
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).polygon(polygon, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(feather))
    clipped = image.copy()
    clipped.putalpha(Image.fromarray((np.asarray(image.getchannel("A"), dtype=np.uint16)
                                     * np.asarray(mask) // 255).astype(np.uint8)))
    return clipped.resize((round(image.width*SCALE), round(image.height*SCALE)), Image.Resampling.LANCZOS)


def triangle(canvas, image, source, destination):
    """Map one textured triangle to its posed position."""
    origin = np.floor(np.min(destination, axis=0)).astype(int)
    extent = np.ceil(np.max(destination, axis=0)).astype(int)+1
    points = destination-origin
    width, height = extent-origin
    affine = np.linalg.solve(np.column_stack((points, np.ones(3))), source).T.ravel()
    patch = image.transform((int(width),int(height)), Image.Transform.AFFINE, affine, Image.Resampling.BICUBIC)
    mask = Image.new("L", patch.size)
    ImageDraw.Draw(mask).polygon([tuple(point) for point in points],fill=255)
    alpha = (np.asarray(patch.getchannel("A"), dtype=np.uint16)*np.asarray(mask)//255).astype(np.uint8)
    patch.putalpha(Image.fromarray(alpha))
    canvas.alpha_composite(patch, tuple(origin))


def pose_leg(canvas, texture, rest, dx, lift, drop, ground, far, hind):
    """Deform the painted upper leg, lower leg and paw along joint rows."""
    old, new = [], []
    for x, y, radius, weight in rest:
        old.append([(x-radius,y),(x+radius,y)])
        # The elbow and hock flex during swing while the grounded toes retain their world position.
        flex = (46 if hind else -58)*math.sin(math.pi*weight)*lift/100
        bend = (x+dx*weight+flex-(22 if far else 0),
                y+drop*(1-weight)+ground*weight-lift*(.9*weight+.16*math.sin(math.pi*weight))-(17 if far else 0))
        new.append([(bend[0]-radius,bend[1]), (bend[0]+radius,bend[1])])
    old, new = np.asarray(old)*SCALE, np.asarray(new)*SCALE
    for i in range(len(rest)-1):
        s = np.vstack((old[i],old[i+1]))
        d = np.vstack((new[i],new[i+1]))
        for ids in ([0,1,2],[1,3,2]):
            triangle(canvas,texture,s[ids],d[ids])


def stride(distance, offset, scale):
    """Drive the planted phase by distance, then swing to the next contact."""
    length = 86
    phase = (distance/length + offset) % 1
    duty = .64
    if phase < duty:
        return (duty/2-phase)*length/scale, 0
    swing = (phase-duty)/(1-duty)
    x = (smooth(swing)-.5)*duty*length/scale
    return x, 95*math.sin(math.pi*swing)**1.25


class WalkTest:
    def __init__(self):
        self.exterior = self.plate("exterior")
        self.interior = self.plate("interior")
        fox = Image.open(ART/"elder-fox.png").convert("RGBA")
        self.body = layer(fox,BODY_MASK,15)
        self.head = layer(fox,HEAD_MASK,18)
        self.tail = layer(fox,TAIL_MASK,15)
        self.front = layer(fox,FRONT_MASK,5)
        self.hind = layer(fox,HIND_MASK,5)
        self.far_front = ImageEnhance.Brightness(self.front).enhance(.69)
        self.far_hind = ImageEnhance.Brightness(self.hind).enhance(.69)
        self.root = self.exterior.crop((1058,35,1275,527)).resize((1740,H),Image.Resampling.BICUBIC)
        self.root = ImageEnhance.Brightness(self.root).enhance(.47).filter(ImageFilter.GaussianBlur(11))
        ys, xs = np.ogrid[:H,:self.root.width]
        bend = 17*np.sin(ys/H*math.pi*1.5)
        edge_alpha = np.clip(np.minimum(xs-bend, self.root.width-1-xs+bend)/35,0,1)
        self.root.putalpha(Image.fromarray(np.uint8(edge_alpha*255)))
        self.doorway = Image.new("L", SIZE, 255)
        ImageDraw.Draw(self.doorway).polygon(
            [(W,261),(938,269),(916,283),(895,302),(879,324),(867,349),(857,378),
             (855,414),(856,441),(863,455),(W,455)],
            fill=0,
        )
        self.doorway = self.doorway.filter(ImageFilter.GaussianBlur(5))

    @staticmethod
    def plate(name):
        return ImageOps.fit(Image.open(ART/f"{name}.png").convert("RGBA"),SIZE,Image.Resampling.LANCZOS)

    def actor(self, scene, x, y, scale, distance, duck, slope=0, doorway=False, rear=0, reach=0):
        canvas = Image.new("RGBA", (self.body.width, self.body.height+62))
        cycle = 2*math.pi*distance/86
        drop = 7*math.cos(2*cycle)+89*duck
        size = scale/SCALE
        tail = self.tail.rotate(3.3*math.sin(cycle-.8)-5*duck,Image.Resampling.BICUBIC,
                                center=(645*SCALE,303*SCALE))
        canvas.alpha_composite(tail,(0,round(drop*SCALE)))
        for far, hind, phase in ((True,True,.50),(True,False,.77),(False,True,0),(False,False,.27)):
            if not far and hind:
                canvas.alpha_composite(self.body,(0,round(drop*SCALE)))
            texture = (self.far_hind if hind else self.far_front) if far else (self.hind if hind else self.front)
            dx, lift = stride(distance,phase,scale)
            if reach and not hind:
                weight = reach * (.56 if far else 1)
                dx += 252*weight
                lift += 198*weight
            paw = 601 if hind else 1250
            ground = (paw-ANCHOR[0]+dx)*slope
            pose_leg(canvas,texture,HIND if hind else FRONT,dx,lift,drop,ground,far,hind)
        head = self.head.rotate(-1.4*math.sin(cycle+.7)-18*duck,Image.Resampling.BICUBIC,
                                center=(1327*SCALE,291*SCALE))
        canvas.alpha_composite(head,(0,round(drop*SCALE)))
        y_padding = 0
        if rear:
            y_padding = 180
            padded = Image.new("RGBA", (canvas.width,canvas.height+y_padding))
            padded.alpha_composite(canvas,(0,y_padding))
            canvas = padded.rotate(rear,Image.Resampling.BICUBIC,
                                   center=(600*SCALE,826*SCALE+y_padding))
        shadow = Image.new("RGBA",SIZE)
        draw = ImageDraw.Draw(shadow)
        draw.ellipse((x-126*scale*3,y-9,x+104*scale*3,y+10),fill=(39,22,27,103))
        for hind, phase in ((True,0),(False,.27),(True,.50),(False,.77)):
            dx,lift = stride(distance,phase,scale)
            if rear and not hind:
                continue
            foot_x = x+(dx+(600 if hind else 1247)-ANCHOR[0])*scale
            foot_y = y+(foot_x-x)*slope
            draw.ellipse((foot_x-16,foot_y-4,foot_x+16,foot_y+5),fill=(40,20,23,round(104*(1-lift/110))))
        shadow = shadow.filter(ImageFilter.GaussianBlur(7))
        canvas = canvas.resize((round(canvas.width*size), round(canvas.height*size)),Image.Resampling.LANCZOS)
        shadow.alpha_composite(canvas,(round(x-ANCHOR[0]*scale),round(y-ANCHOR[1]*scale-y_padding*size)))
        if doorway:
            shadow.putalpha(ImageChops.multiply(shadow.getchannel("A"), self.doorway))
        scene.alpha_composite(shadow)

    def frame(self, t):
        if t < 5.47:
            frame = self.exterior.copy()
            travel = min(t,5.47)*102
            x = 370+travel
            self.actor(frame,x,568-.223*travel,.245-.000072*travel,travel,
                       smooth((t-3.59)/1.1),slope=-.223,doorway=True)
            approach = smooth((t-3.42)/2.07)
            frame = camera(frame,1.075+.92*approach,.48+.24*approach,.57-.065*approach)
        else:
            frame = self.interior.copy()
            travel = (t-5.47)*103
            self.actor(frame,226+travel,516,.21,travel+558,1-.7*smooth((t-5.47)/.49))
            frame = camera(frame,1.17,.44,.55)
        if 4.87 <= t <= 5.98:
            progress = smooth((t-4.87)/1.11)
            edge = W+40-progress*(W+1785)
            frame.alpha_composite(self.root,(round(edge),0))
        return frame.convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    temp = args.output.with_suffix(".partial.mp4")
    shot = WalkTest()
    command = [imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-y","-f","rawvideo","-pix_fmt","rgb24",
               "-s",f"{W}x{H}","-r",str(FPS),"-i","-","-c:v","libx264","-threads","4","-preset","fast",
               "-crf","16","-pix_fmt","yuv420p","-movflags","+faststart",str(temp)]
    with subprocess.Popen(command,stdin=subprocess.PIPE) as encoder:
        for index in range(6*FPS):
            encoder.stdin.write(shot.frame(index/FPS).tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("Could not encode fox motion test")
    temp.replace(args.output)


if __name__ == "__main__":
    main()
