# Using TRINETRA

First [install it](INSTALLATION.md) and sign in as the administrator you created. Use it only for cameras you own or may use, tell
people that they are filmed, and read the [privacy rules](SECURITY_AND_PRIVACY.md) before following anybody.

## The first camera

1. **Sites → Add site.** A site is one place, such as a building.
2. On the site's page, **Change networks**, and enter the network your cameras are in, such as `192.168.1.0/24`. TRINETRA refuses to
   connect to any other address.
3. **Cameras → Add camera.** Choose how it connects:
   - **ONVIF**, which most network cameras support. **Find on the network** looks for them.
   - **By manufacturer**, for Hikvision, Dahua and Axis cameras and recorders. Give the channel.
   - **RTSP address**, for anything else, including phone apps that act as a camera.
   - **USB**, for a camera plugged into the server.
4. The camera's page shows its picture, or says what is wrong. Give each camera a user name of its own with viewing rights only.

If the picture is a few seconds behind, the camera's video cannot be sent the fast way. Choose H.264 without B-frames in the camera's
own settings.

## Finding and following people

1. **Edit camera**, and turn on **Find people in this camera's video**. This takes computing power: see [measured speed](AI_ENGINE.md#speed).
2. To follow people between cameras, open the site, choose **Change God's Eye**, turn it on, say why, and choose how soon people are
   forgotten.
3. **God's Eye** then lists the people seen as Person 1, Person 2 and so on. Open one to see where they were and when.

TRINETRA does not know names or faces. It compares clothing and build, so **it makes mistakes**, above all with similar clothes. Look at
the pictures yourself. If a sighting is of a different person, choose **This is someone else**. Never act against somebody because of a
match alone.

## Alerts and incidents

1. On a camera's page choose **Alert rules → Add rule**: someone in an area, crossing a line, staying too long, too many at once,
   the camera stops working, or somebody covers or moves it. Mark the area on the picture, and set the hours. Rules about people need **Find people** turned on.
2. New alerts are counted in the menu. Open one, choose **I am looking at it**, and close it when it is dealt with.
3. **Make it an incident** if there is more to it. An incident collects alerts and notes in one place.
4. To get alerts by email, first set up the mail server in `/etc/trinetra/settings.env`, then choose what to get on your account page.

## Recordings

Under **Edit camera**, record never, only around alerts, or always. Footage is kept for as long as the site's page says, and shorter if the disk
fills up. Under **Recordings** choose a camera and time, and **Save this as a file** to keep a part for longer.

## Map

**Map → Add a map** takes a picture of a floor or an area. Place the cameras on it by clicking.

## People who sign in

**People → Add person.** Give each person their own account and only the role they need:

| Role | Can do |
|---|---|
| Viewer | Watch cameras at chosen sites |
| Security operator | Also handle alerts and follow people |
| Site administrator | Manage cameras at chosen sites |
| Organisation administrator | Manage every site, camera and person |
| Auditor | Read the activity log, but not watch video |
| Super administrator | Run the whole installation |

Everybody should turn on the sign-in code from an authenticator app on their account page. The **Activity log** shows who did what.
