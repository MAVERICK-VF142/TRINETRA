# AI engine

How TRINETRA finds people and vehicles, reads number plates, follows people between cameras, how well it does so, and what must be settled before selling it.

## How it works

One process, `godseye vision`, handles every camera with finding people or vehicles turned on. About five times a second for each camera it:

1. **Finds people and vehicles** in the newest picture with YOLOX. Cars, motorcycles, buses, trucks and bicycles count as vehicles, and each keeps the type that most pictures agreed on.
2. **Follows them within the camera** by movement, using the ByteTrack method. Steps 3 and 4 are for people only.
3. **Describes how they look.** From up to 10 clear views it makes a list of 768 numbers. Views where someone is small, cut off or hidden behind another person are not used.
4. **Decides who it is** after 4 clear views, by comparing with everyone still remembered at that site.

| Likeness to an earlier person | What happens |
|---|---|
| 0.65 or more | Same person, same number |
| 0.55 to 0.65 | New number, with a suggestion for an operator |
| Below 0.55 | New number |

Likeness is the average of the three most similar earlier sightings. Two people in the same picture never get the same number.
Once a minute the **second look** judges all sightings of a site together, up to the latest 2,000. It joins the two groups of sightings that are most
alike on average, again and again, down to a likeness of 0.70. So two numbers can become one, and one number can become two. Two groups are not
joined if more than a fifth of the smaller one was in a picture together with the other. A single time does not count, because the tracker sometimes outlines
one person twice. What an operator decided is never changed. Sightings that already share a number count as 0.05 more alike, so that numbers stay steady. It runs in the recorder process, away from the live video.

Nobody is compared between sites. When the machine is too slow, it skips pictures instead of falling behind, and live video is not affected.

## Number plates

At sites where it is turned on, the worker also looks at each vehicle up to 30 times, at most every 0.4 seconds, until its plate is clear.
One small model finds the plate, a second one reads it. A plate is stored only when two readings say exactly the same, and in
both the least certain character scored 0.6 or more. After that the vehicle is not read again.

A plate is the only thing that connects a vehicle's appearances on several cameras. Vehicles are never matched by how they look. Characters
that cameras confuse count as the same in searches and alerts: O, Q, D and 0; I and 1; Z and 2; S and 5; G and 6; B and 8. So a search can also find
a plate that only looks similar. Compare it with the picture.

At sites in the Indian time zone, a reading that begins like an Indian plate but lacks the rest is thrown away, because the reader sometimes drops
a character without being any less sure. Plates of other forms, such as army, trade and old plates, may be thrown away too if they begin like that.

Measured on 36 plates that people could read, in pictures from Wikimedia Commons, most of them Indian and several with two lines:

| One look at each plate | Right | Wrong | No answer |
|---|---|---|---|
| Reader as published | 17 | 10 | 9 |
| With a 4% margin around the plate and the check above | 21 | 1 | 14 |

**On new pictures the change did not help.** On 16 other plates, from India, Bhutan and elsewhere, that were not used for choosing anything, the published reader had
10 right, 1 wrong and 5 without an answer, and the changed one 10, 2 and 4. So most of the gain above comes from having chosen on the same pictures.
Both wrong readings confused the first letter and scored over 0.9: a high score does not mean that a plate is right.

Limits of this measurement:

- **It is small.** Expect worse results elsewhere.
- Plates in other scripts are not understood. One of five Bengali plates was read as if it were Latin.
- Many are close, sharp photos. On three street videos, where few plates were large enough, most vehicles passed without a reading, and letters
  such as I and T were confused in one of them. Vans are often called trucks, and sometimes cars.
- The reader gives at most 10 characters, so the few longer plates cannot be read. India is not among the regions that its authors list.
- Nothing was measured at night, in rain or at speed. A camera needs to show the plate large and sharp: plates less than 32 pixels wide are ignored.

## Alert rules

After each picture, the worker checks the camera's rules against the point where each person or vehicle touches the ground:
the middle of the bottom edge of its outline.

| Rule | Applies when |
|---|---|
| In an area | They are inside in two pictures. Leaving for 3 seconds and coming back counts again. |
| Crossing a line | Their path passes between the ends of the line, in the chosen direction. Standing on it does not count. |
| Staying too long | They are inside for the whole time, with gaps of up to 3 seconds |
| Too many at once | The number is reached for 2 seconds. It must stay lower for 10 seconds before it counts again. |
| A certain number plate | A plate on the list was read, or any plate that is not on it. Each plate gets an alert of its own. |
| Camera stopped | There was no picture for the chosen time. The stream supervisor checks this one, not the worker. |

A repeat within the rule's quiet time joins its open alert, and so does a cause that simply goes on. After an operator closes the
alert, the next time is a new one. If the picture hides someone's feet, the point is wrong, so mark areas where the ground is visible.
If someone is lost from view and found again, their time in an area starts over.

## Accuracy

Measured on two sets of labelled footage that the model was not trained on:

- **Terrace**, from [EPFL](https://www.epfl.ch/labs/cvlab/data/data-pom-index-php/): four cameras, about 90 seconds, 8 labelled people, most of them in
  dark jackets and jeans.
- **[WILDTRACK](https://www.epfl.ch/labs/cvlab/data/data-wildtrack/)**, also from EPFL: seven cameras on a crowded square, 184 people in the part that was used.

| Question | Terrace | WILDTRACK |
|---|---|---|
| Labelled people that were found | 85% | 67% |
| Pairs joined under one number that really are the same person, first look | 83% | 82% |
| The same after the second look | **91%** | **89%** |
| Pairs that belong together and were joined, first look | 44% | 57% |
| The same after the second look | **56%** | **62%** |
| Numbers given after the second look | 20 for 8 people | 233 for 184 people |

**So after the second look about one join in ten is wrong, and one person often still gets more than one number.** Before it, for up to a minute,
it is about one in five. Treat a match as a lead to check, never as proof.
When two people look alike but not enough, TRINETRA only suggests that they may be the same.

### The look of a camera

Light, colours and angle make everybody on one camera look a little alike. TRINETRA takes away how the average person on a camera
differs from the average person at the site. It learns this from the sightings it keeps, and does little until a camera has seen many different people.
Together with a stricter limit (0.65 in place of 0.55), this raised the share of right joins on WILDTRACK from 28% to 82%. On Terrace it stayed the
same, and fewer sightings were joined than before: 44% in place of 56%.

### With many sightings

The sets above are short. The demo server plays the Terrace videos over and over, which gave 2,000 sightings of 8 people in half an hour. For 778 of them the labels
could be carried over. Replayed minute by minute, the second look was right in 86% of its joins and found 68% of what belongs together, in 49 numbers. A first version that let a single
clash keep two groups apart found only 26%. Usually about 40 of the 1,500 sightings in the replay changed their number in a minute. The same videos repeat, so real days will be harder.

### Other models that were tried

How often the closest match on another camera is the right person:

| Model | Terrace | WILDTRACK | Licence and training data |
|---|---|---|---|
| Youtu ReID (used) | 85% | 70% | See [below](#models-and-licences) |
| [ViT-Tiny](https://huggingface.co/obendidi/reid-vit-tiny-ONNX) | 86% | 59% | Apache-2.0; its author states that all training data allows commercial use |
| [CLIP-ReID](https://github.com/Syliz517/CLIP-ReID), trained on Market-1501 | 88% | 60% | MIT; five times slower |
| OSNet-AIN | about 50% to 65% | not finished | |

None was better on both, and using two at once did not help. ViT-Tiny is the one to look at if the licence of the present model becomes a problem.

Limits of this measurement:

- The limits and the strength of the correction were chosen on this same footage. Expect somewhat worse results elsewhere.
- For WILDTRACK, one picture every two seconds was used, and tracks came from the labels. The tracker itself was only measured on Terrace, where 95% of
  each track stays on one person.
- Both are in daylight. Nobody has tested it at night, in rain, from high ceilings or with real installed cameras.
- A change of clothes starts a new number. People in uniforms will be mixed up.

To repeat it, see `scripts/evaluate_reid.py`. It covers Terrace only. EPFL allows research use of that footage only, and states no
terms for WILDTRACK, so neither is in this repository.

## A covered or moved camera

This needs no neural network. Once a second the outlines in the picture are compared with what the camera usually shows. The middle value of the
last ten looks is used, so passers-by disappear. The limits were chosen on five cameras of WILDTRACK, in a crowd: ordinary views scored 0.46 or more,
views turned by 3% or more of the picture 0.35 or less, and the limit is 0.37. Pictures that were covered or blurred by software lost at least 80% of their detail, and
the limit is 70%. It has not been tried on real tampering. Switching off the lights at night can look like covering the camera.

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

The database of that machine is on a hard disk, where waiting for one save takes about 46 ms. So the worker does not wait, except when
a rule applies. With the same four cameras that raised it from 10 to 17 pictures a second. If the power fails, about the last second
of sightings can be lost.

Finding and reading a plate takes about 20 ms on the GTX 1650 and 88 ms on the processor of the same machine.

### Recognising people among many

Everybody known at a site is held in memory, with the latest 10 looks of each person on each camera. It is read again only when an operator, the second look or
the deletion of old data changed who is who. Time to compare one person with all others, on the server with the GTX 1650:

| Looks held | People | Time | Memory |
|---|---|---|---|
| 1,022 (demo site) | about 60 | 0.6 ms | about 5 MB |
| 10,000 (made up) | 2,000 | 7 ms | 92 MB |
| 50,000 (made up, the most that is held) | 10,000 | 38 ms | 461 MB |

Before, every look was read from the database for each person. With 9,000 sightings that took 0.7 to 0.9 seconds, during which no camera was watched: 1.4 pictures
a second for seven cameras. After the change it was 22.6. The seven cameras need about 35, so pictures are still skipped.

## Models and licences

| Model | Published licence | Trained on |
|---|---|---|
| [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) | Apache-2.0 | COCO |
| [Youtu ReID](https://github.com/opencv/opencv_zoo/tree/main/models/person_reid_youtureid) | Apache-2.0 | [Market-1501, DukeMTMC and MSMT17](https://github.com/ReID-Team/ReID_extra_testdata), as far as its authors state |
| [Plate finder](https://github.com/ankandrew/open-image-models), YOLOv9-t | MIT | Not checked |
| [Plate reader](https://github.com/ankandrew/cnn-ocr-lp), CCT-XS | MIT | Not checked |

**Settle this before selling TRINETRA.** For the two plate models, find out what they were trained on, and whether the YOLOv9 design has terms of its own. The Youtu ReID file is offered under Apache-2.0, but it was trained on academic datasets.
[DukeMTMC was withdrawn in 2019](https://arxiv.org/pdf/2303.13735), and we have not confirmed that the other two allow commercial use.
Before a commercial release, get legal advice or train a replacement on data with clear rights. The model is one file behind one class,
so replacing it is a small change, but the limits above must then be measured again.
