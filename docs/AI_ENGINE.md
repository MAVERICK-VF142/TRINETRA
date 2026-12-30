# AI engine

How TRINETRA finds people and follows them between cameras, how well it does so, and what must be settled before selling it.

## How it works

One process, `godseye vision`, handles every camera with finding people turned on. About five times a second for each camera it:

1. **Finds people** in the newest picture with YOLOX.
2. **Follows them within the camera** by movement, using the ByteTrack method.
3. **Describes how they look.** From up to 10 clear views it makes a list of 768 numbers. Views where someone is small, cut off or hidden behind another person are not used.
4. **Decides who it is** after 4 clear views, by comparing with everyone still remembered at that site.

| Likeness to an earlier person | What happens |
|---|---|
| 0.55 or more | Same person, same number |
| 0.45 to 0.55 | New number, with a suggestion for an operator |
| Below 0.45 | New number |

Likeness is the average of the three most similar earlier sightings. Two people in the same picture never get the same number.
Nobody is compared between sites. When the machine is too slow, it skips pictures instead of falling behind, and live video is not affected.

## Accuracy

Measured on the "terrace" sequence from [EPFL](https://www.epfl.ch/labs/cvlab/data/data-pom-index-php/): four cameras,
about 90 seconds, 8 labelled people. It is a hard case for matching by looks, because most of them wear dark jackets and jeans.

| Question | Result |
|---|---|
| Labelled people that were found | 85% |
| Tracks that stay on one person | 95% |
| The most similar track on another camera is the right person | 85% |
| Pairs of sightings joined under one number that really are the same person | 82% |
| Pairs that belong together and were joined | 56% |
| Numbers given to the 8 people | 18 |

**So about one join in five is wrong, and one person often gets more than one number.** Treat a match as a lead to check, never as proof.

Limits of this measurement:

- It is one short sequence, and the matching limit was chosen on the same footage. Expect different results elsewhere.
- Nobody has tested it at night, in rain, from high ceilings or with real installed cameras.
- A change of clothes starts a new number. People in uniforms will be mixed up.

To repeat it, see `scripts/evaluate_reid.py`. EPFL allows research use of the footage only, so it is not in this repository.

## Speed

Median time for one picture, or for one view of one person:

| Step | GTX 1650 (4 GB) | Processor of the same machine, 12 threads |
|---|---|---|
| Finding people, `yolox_s` (default) | 24 ms | 102 ms |
| Finding people, `yolox_tiny` | 9 ms | 24 ms |
| Describing one view of a person | 9 ms | 22 ms |

Running live with four cameras and several people in each view, the GTX 1650 machine examined 12 to 20 pictures a second, against the
20 it aims for. **Four busy cameras are about its limit** with `yolox_s`. Quiet cameras cost less. It used about 0.5 GB of
graphics memory and 1.5 GB of RAM.

## Models and licences

| Model | Published licence | Trained on |
|---|---|---|
| [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) | Apache-2.0 | COCO |
| [Youtu ReID](https://github.com/opencv/opencv_zoo/tree/main/models/person_reid_youtureid) | Apache-2.0 | [Market-1501, DukeMTMC and MSMT17](https://github.com/ReID-Team/ReID_extra_testdata), as far as its authors state |

**Settle this before selling TRINETRA.** The Youtu ReID file is offered under Apache-2.0, but it was trained on academic datasets.
[DukeMTMC was withdrawn in 2019](https://arxiv.org/pdf/2303.13735), and we have not confirmed that the other two allow commercial use.
Before a commercial release, get legal advice or train a replacement on data with clear rights. The model is one file behind one class,
so replacing it is a small change, but the limits above must then be measured again.
