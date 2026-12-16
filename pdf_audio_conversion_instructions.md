# PDF to Audio Conversion Instructions
## Preserving Questions Exactly as in Original Document

### Objective
Convert PDF documents to audio format while maintaining the actual questions exactly as they appear in the original, without adding or changing content.

### General Guidelines
1. **Preserve Original Structure**
   - Maintain exact question numbering and formatting from the source document
   - Keep all original text, including headers, footers, page numbers (if applicable)
   - Do not modify, rephrase, or summarize any content

2. **Content Integrity**
   - Read each question word-for-word exactly as written in the PDF
   - Do not add explanations, context, or conversational elements beyond what's in the document
   - Do not change the order of questions
   - Maintain all formatting including bullet points, numbered lists, and technical details

3. **Audio Output Format**
   - Use natural AI voices for audio conversion
   - Ensure clear audio quality with appropriate pacing
   - Maintain original audio speed (do not accelerate or slow down)
   - Save in MP3 format for compatibility and offline listening

### Conversion Process Steps
1. **Preparation**
   - Open the PDF in a viewer to confirm all questions are visible
   - Verify the document has selectable text (not scanned images)
   - Identify any special formatting that should be preserved

2. **Audio Conversion**
   - Upload the PDF through the existing system interface
   - The system automatically identifies question formats
   - Select natural-sounding AI voices for audio generation
   - Set playback speed to 1x (normal speed) 
   - Convert the entire document maintaining original structure
   - Audio will contain introduction, questions from PDF, and conclusion

3. **Quality Check**
   - Listen through entire audio file
   - Verify that all questions match the original exactly
   - Confirm no extra text, dialogue, or made-up content was added beyond your source material
   - Ensure audio quality is clear and consistent

### Important Notes
- When converting scanned PDFs, use OCR capabilities to extract text first
- Do not enable summarization features or question answering during conversion
- Avoid "lecture" or "podcast" modes that may restructure content
- Save both audio file and transcript for verification purposes

### System Capabilities
The existing PDF2Audio system in this codebase:
- Automatically detects question formats in PDF documents
- Preserves all content exactly as it appears in the original
- Maintains formatting including headers, footers, page numbers, and special characters
- Uses natural voices for audio generation with appropriate pacing
- Generates MP3 files for offline listening

### Recording Speed Control (New Feature)
The system now supports adjustable playback speed through the Piper TTS engine's `length_scale` parameter:
- **Default**: 1.0 (normal speed)
- **Slower**: 1.2-1.5 (for better comprehension) 
- **Faster**: 0.8-0.9 (for quicker review)

The new speed control is available in the interface as a slider that ranges from 0.5x to 2.0x speed.

### System Behavior
The system creates a complete podcast experience with:
1. **Introduction** - Generated automatically (e.g., "Welcome to another episode of Aviation Insight")
2. **Questions from PDF** - Actual questions extracted exactly as they appear in your source document
3. **Answers from PDF** - Responses that come directly from your PDF content
4. **Conclusion** - Generated automatically

### Key Requirement: No Made-up Questions
The system ensures:
- Only actual questions from your PDF are included in the audio
- No additional questions or content is generated beyond what's in your source material
- The introduction and conclusion are generated, but the core question content is preserved exactly as it appears in your PDF

### Example of Correct Output
If your PDF contains:
1. What is the function of a vortex generator? Answer - It is designed to delay or prevent separation of the boundary layer. (Page Reference: JSAT 1-13)

The audio output should contain:
- Introduction: "Welcome to another episode of Aviation Insight..."
- Question: "What is the function of a vortex generator?" 
- Answer: "It is designed to delay or prevent separation of the boundary layer."

And NOT include any additional questions not present in your source document.

### Best Practices
- Always start with the original document to verify accuracy before conversion
- Use the same voice throughout the document for consistency
- Test a short section first to ensure proper format preservation
- Save multiple versions (audio and transcript) for quality control

### Troubleshooting
If you notice issues:
- Verify that your PDF contains only questions and answers without extra introductory text
- Ensure the document is properly formatted for question extraction
- Check that no additional content was inadvertently included in the PDF source