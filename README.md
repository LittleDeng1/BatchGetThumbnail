# BatchGetThumbnail
Get thumbnail from Apple Music for whole folder, made by Google Gemini Free Tier.

Supposed to be used personally.

All output texts are in Chinese (Simplified).

Steps:
1. Type in a folder path (Drag & Drop supported)
2. Exclude "Extended" "Radio" etc. during search (Y/N)
3. Minimal match accruacy for later step (0-99, default 60)
4. Get file name / ID3 tags from the folder
5. Download thumbnails (Max available quality and 1280px-Q90)
###### Method 1: File Name (Artist - Title)
###### Method 2: ID3 tag (Artist - Title)
###### Method 3: ID3 tag (Artist - Album) (Skip to filename for artist if no tag, skip to next method if no album tag)
###### Method 4: Redo method 1-3, but split characters between mutiple artists
###### Method 5: Redo method 4, but search with first artist only (Skip if only 1 artist)
###### Method 6: Redo method 1-5, but using Ben Dodson's API
7. Manual search with custom search query, using Ben Dodson's API (Y/N)
8. Done! And output a list for failed / skipped tracks
