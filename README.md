# Node Variable

Version 0.3.9. Lists the notification substitution variables for the nodes on your eisy so each one can be copied into a notification, like the old PG3x Nodes tab did.

## Use

1. Turn on **Allow API Access** for this plugin (Configuration page) and restart it. The **Variable Viewer** node's **Connection** line should read Connected.
2. On the **Variable Viewer** node run **Node** and pick from the dropdown: None (clear), System variables, User variables, Everything, a whole plugin (for example `All n001 nodes`) or one node by name. **Reload From eisy** refreshes the list of nodes. The plugin also re-reads the list by itself about every half hour, so nodes added later (for example by a newly installed plugin) show up in the dropdown without any action. The variables already on the page are not redrawn by that: pick the node again or run **Reload From eisy** for that.
3. The node shows ten variables per page as pairs of lines: a numbered *Description* line (for example `11 of 17: Front Door Sensor: Name of the node`) and a *Variable* line (for example `${sys.node.n001_front_door.name}`). **Next Page** / **Previous Page** move through the list.
4. Copy the variable you want from its *Variable* line and paste it into your notification (see **Copying variables** below).
5. **Search** is a dropdown too. It keeps only the variables you pick: names, addresses, raw values, or any property name in the current list. **Clear Search** shows the whole list again. Raw values are only listed when Detail Level is set to Plus raw values.
6. **Detail Level** has two choices. **Basic** lists the name, the address and each property of the node. **Plus raw values** lists the same variables and also, for each property, a second variable ending in `.raw` that gives the raw value instead of the formatted one.
7. **Export To File** writes the whole list to `notify_vars.txt` in the plugin's `files` folder (overwritten each time). The **Last Export** line shows the time of the export, or "Nothing exported yet" when there is no export file. The file ends with a *Triggering node forms* section: the same names and properties with a number sign in place of the node address (`${sys.node.#.name}`), which means the node that ran the program. It has one line per distinct name or property, because these forms do not depend on the address. They are only in the file, not on the node page.
8. To download the exported file, open the plugin's **Files** tab, right-click `notify_vars.txt` and choose **Download**. The Files tab has no download button. It shows when **Allow File Manager** is on for the plugin (eisy-ui 1.4.13 and later).
9. Optional text input: the Configuration page has `find` (a node, `n001_*`, `system`, `variables`, `all`) and `search` (any text). They always show what the viewer currently shows, and changing or clearing one and saving applies it to the viewer.

## Copying variables

Each variable on the Variable Viewer page is ordinary text, so you can copy it the usual way on your computer:

- Highlight the *Variable* line with the mouse, then press **Ctrl+C** (**Cmd+C** on a Mac); or
- Right-click the *Variable* line and choose **Copy**.

Then paste it into your notification with **Ctrl+V** (**Cmd+V** on a Mac), or with a right-click and **Paste**. Copy the whole variable, including the `${` at the start and the `}` at the end. You can also download the exported file (step 8) and copy variables from it in any text editor.

## What is listed

- For every node: its name (`.name`), its address (`.addr`) and each property its node type supports. A property the node has reported a value for, but its node type does not list, is included too. At Detail Level Plus, each property is also listed in a raw-value form ending in `.raw`.
- System: `${sys.date}`, `time`, `time12`, `time24`, `sunrise`, `sunrise12`, `sunrise24`, `sunset`, `sunset12`, `sunset24`.
- User variables: `${var.1.<id>}` (integer) and `${var.2.<id>}` (state).
- Format tags `:url` and `:std` may be added at the very end of any variable.

Syntax is from the Universal Devices wiki page "EMail and Networking Substitution Variables" (written for the ISY-994i). Nodes from plugins use their full address in the variable, for example `${sys.node.n001_front_door.ST}`.

## Known limits

- eisy-ui shows a text-entry command parameter as a 0-255 number picker, so Node, Search and Detail Level are dropdowns whose entries are rebuilt from the live eisy; free text goes through the Configuration page.
- The Node dropdown lists at most 1,500 entries: the four fixed choices, one `All nnn nodes` line per plugin, then the nodes in alphabetical order. On a larger installation the viewer's Selection line says how many nodes the dropdown lists when nothing is selected; type a node address or name in the **find** box on the Configuration page to reach the rest.
- The eisy core puts a backslash in front of a number sign or equals sign in text it stores. That is why the number sign forms are in the export file only (written directly, so exact), and why the note line spells out "the number sign". Quotes and ampersands are removed from the page text, and equals signs are shown as a dash.
- The two note lines are written onto the node each time the plugin starts or reloads (first set to 0, then to 1 with the text), because the core keeps old display text when the value does not change. Blank lines are refreshed the same way, so old text does not stay behind.
- The Files tab needs **Allow File Manager** (`fileManager`) in the plugin's registration. The plugin only logs changes made to files in that folder; it never alters your files.
- Variable values and the list of properties each node type supports are read from the eisy. If either read fails, the problem is logged and the list is built from what is available, so it may be shorter than expected.
- Variables not documented on the wiki (for example alert variables) are not listed.
- Names longer than 200 characters are shortened on the page (not in the file).
- The plugin updates its dropdown lists and display text through profile updates. If the eisy refuses one, the plugin sends its own profile again once and retries. After an eisy restart the eisy can need several minutes to finish starting, so for the first 10 minutes after the plugin starts it keeps trying quietly (after 10, 20 and 40 seconds, then every minute) and shows no notice; the **Connection** line may read "Waiting for eisy to finish starting" in the meantime. If the eisy still refuses after that, the plugin logs the eisy's own answer, shows a notice, and goes on trying every 5 minutes; the notice goes away by itself once an update is accepted (see Troubleshooting). It sends only the entries whose text changed.
- The plugin keeps one small marker in its own `persist` folder: that a read of your eisy has worked at least once. It matters only in one rare case, when the eisy sends the plugin no login message at all within 25 seconds of the start. With the marker, the plugin then waits quietly for up to 10 minutes (the eisy is probably still starting); without it (a new install) it reports the problem after 25 seconds. When Allow API Access is off, the eisy does send a login message, without a user name and password, and the notice is shown at once whether or not the marker exists.

## Troubleshooting

- **After an eisy restart the viewer says "Waiting for eisy to finish starting".** The eisy answers slowly or refuses requests while it loads, which can take several minutes on a large installation. Nothing needs to be done: the plugin tries again by itself for 10 minutes and the page fills in when the eisy is ready. If it is still waiting after that, a notice appears (see below).
- **The Connection line says Allow API Access is needed.** Turn on **Allow API Access** for the plugin (Configuration page) and restart it. When that setting is off, the notice shows at once after a start. In the rare case that the eisy sends no login message at all, a new install reports it after about 25 seconds, and a plugin that has read your eisy before waits quietly for 10 minutes first, because the eisy may still be starting.
- **The Variable Viewer page says "Profiles loaded but nodedefs missing".** That message comes from eisy-ui: it found no node definition for the viewer in the profiles the eisy holds. This plugin sends its profile when it starts. Look in the plugin log for `Profile update refused`, which quotes the eisy's own answer, and for any error near the first start. Do not keep pressing **Re-create profiles**: it rebuilds the profiles of every plugin, and one user reported it ending in Internal server error. Restart the plugin first (updating or reinstalling alone does not clear a stuck state; a restart does). If it still fails, reboot the eisy and restart the plugin again. If it still fails, uninstall the plugin, reboot, install it again, and send the log lines from the first start to the author.
- **A notice says the eisy refused a profile update.** The plugin has already tried to clear the problem by sending its own profile again, and after a restart it also waited 10 minutes for the eisy to finish starting. Until an update is accepted the Node dropdown lists only None, System variables, User variables and Everything, and some display text may be out of date. Type a node address or name in the **find** box on the Configuration page to choose a node. The plugin tries again every 5 minutes and the notice goes away by itself when it works; **Reload From eisy** tries again at once.
- **Versions before 0.3.8 on a large installation.** The Node dropdown was written in a form the eisy refuses when it has about 280 entries or more, which left the viewer page without its definition. Version 0.3.8 writes it as a range instead. Restart the plugin after updating.
- **Debug logs contain your eisy login.** At the Debug log level the platform's own log lines (not this plugin's) include the eisy login information it hands to the plugin: a user name and a long token. Before you post or send a Debug log, replace the `isy_username` and `isy_password` values with xxx. If one was shared by mistake, treat it as exposed.

## Tests

`python3 -m pytest tests/` from the plugin folder (needs `udi_interface`).

## Acknowledgements

Developed with eisy-ai.
