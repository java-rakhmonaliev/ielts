from django.core.management.base import BaseCommand
from django.core.files.base import ContentFile
from listening.models import ListeningTest
from listening.services.html_generator import generate_html as generate_listening_html
from reading.models import ReadingTest
from reading.services.html_generator import generate_html as generate_reading_html
from exams.models import MockExam, WritingPrompt


class Command(BaseCommand):
    help = "Seeds a sample CEFR Multi-level test set (Listening, Reading, Writing, Mock Exam)."

    def handle(self, *args, **options):
        self.stdout.write("Seeding Uzbekistan CEFR Multi-level sample materials...")

        # 1. CEFR Listening Test (6 parts, 35 questions)
        l_parts = [
            {
                "part_number": 1,
                "title": "Part 1: Announcements and Short Statements",
                "instructions": "You will hear short recordings. For questions 1-6, choose the correct answer A, B, or C.",
                "blocks": [
                    {
                        "type": "mcq",
                        "title": "Questions 1–6",
                        "instructions": "Choose the correct letter A, B, or C.",
                        "questions": [
                            {"num": 1, "stem": "Where is the announcement taking place?", "options": {"A": "At an airport", "B": "At a railway station", "C": "In a library"}},
                            {"num": 2, "stem": "What time will the delayed train depart?", "options": {"A": "14:15", "B": "14:45", "C": "15:30"}},
                            {"num": 3, "stem": "Why is the museum gallery closed today?", "options": {"A": "Scheduled renovation", "B": "Staff meeting", "C": "Special event"}},
                            {"num": 4, "stem": "What should passengers do with large baggage?", "options": {"A": "Keep it with them", "B": "Check it at counter B", "C": "Leave it outside"}},
                            {"num": 5, "stem": "What is the weather forecast for tomorrow?", "options": {"A": "Heavy snow", "B": "Sunny and mild", "C": "Rain and thunderstorms"}},
                            {"num": 6, "stem": "Which service is temporarily unavailable?", "options": {"A": "Online booking", "B": "Ticket refund", "C": "Seat selection"}},
                        ],
                    }
                ],
            },
            {
                "part_number": 2,
                "title": "Part 2: Short Dialogues",
                "instructions": "You will hear conversations between two people. For questions 7-12, choose A, B, or C.",
                "blocks": [
                    {
                        "type": "mcq",
                        "title": "Questions 7–12",
                        "instructions": "Choose the correct letter A, B, or C.",
                        "questions": [
                            {"num": 7, "stem": "What did the man forget to bring?", "options": {"A": "His passport", "B": "The conference pass", "C": "His presentation notes"}},
                            {"num": 8, "stem": "How will they travel to the research center?", "options": {"A": "By taxi", "B": "By metro", "C": "On foot"}},
                            {"num": 9, "stem": "What does the woman recommend buying?", "options": {"A": "A tablet", "B": "A laptop", "C": "A desktop computer"}},
                            {"num": 10, "stem": "When is the project deadline?", "options": {"A": "This Friday", "B": "Next Monday", "C": "End of next week"}},
                            {"num": 11, "stem": "Why was the customer dissatisfied?", "options": {"A": "Damaged parcel", "B": "Late delivery", "C": "Wrong color"}},
                            {"num": 12, "stem": "Where will they meet for lunch?", "options": {"A": "The university canteen", "B": "The garden cafe", "C": "The Italian bistro"}},
                        ],
                    }
                ],
            },
            {
                "part_number": 3,
                "title": "Part 3: Extended Conversation",
                "instructions": "You will hear a conversation between students discussing an assignment. For questions 13-17, complete the notes with ONE WORD or A NUMBER.",
                "blocks": [
                    {
                        "type": "note",
                        "title": "Questions 13–17: Field Trip Preparation",
                        "instructions": "Write NO MORE THAN ONE WORD AND/OR A NUMBER for each answer.",
                        "rows": [
                            "Trip destination: River {{ 13 }} valley",
                            "Departure time: {{ 14 }} am sharp",
                            "Required equipment: digital {{ 15 }} and notebook",
                            "Student group leader: Professor {{ 16 }}",
                            "Final report length: {{ 17 }} pages maximum",
                        ],
                    }
                ],
            },
            {
                "part_number": 4,
                "title": "Part 4: Matching Statements to Speakers",
                "instructions": "You will hear five people talking about language learning. For questions 18-22, choose which statement (A-G) matches each speaker.",
                "blocks": [
                    {
                        "type": "matching",
                        "title": "Questions 18–22: Speaker Opinions",
                        "instructions": "Match each speaker with their viewpoint. Use letters A–G.",
                        "pool": [
                            {"letter": "A", "text": "Daily practice with native speakers is essential"},
                            {"letter": "B", "text": "Watching foreign movies improved my comprehension most"},
                            {"letter": "C", "text": "Reading newspapers helped build my vocabulary"},
                            {"letter": "D", "text": "Grammar drills were the key to my confidence"},
                            {"letter": "E", "text": "Mobile language apps make learning effortless"},
                            {"letter": "F", "text": "Writing essays every week was the most effective method"},
                            {"letter": "G", "text": "Immersion in a foreign country is irreplaceable"},
                        ],
                        "slots": [
                            {"num": 18, "prompt": "Speaker 1"},
                            {"num": 19, "prompt": "Speaker 2"},
                            {"num": 20, "prompt": "Speaker 3"},
                            {"num": 21, "prompt": "Speaker 4"},
                            {"num": 22, "prompt": "Speaker 5"},
                        ],
                    }
                ],
            },
            {
                "part_number": 5,
                "title": "Part 5: Interview / Radio Talk",
                "instructions": "You will hear an interview with an urban planner. For questions 23-28, choose the correct answer A, B, or C.",
                "blocks": [
                    {
                        "type": "mcq",
                        "title": "Questions 23–28",
                        "instructions": "Choose the correct letter A, B, or C.",
                        "questions": [
                            {"num": 23, "stem": "What is the main goal of the green corridors project?", "options": {"A": "To reduce urban heat and traffic", "B": "To attract international tourists", "C": "To create new shopping districts"}},
                            {"num": 24, "stem": "How were local residents involved in the design?", "options": {"A": "Via online surveys only", "B": "Through community workshops", "C": "They were not consulted"}},
                            {"num": 25, "stem": "What unexpected obstacle arose during phase one?", "options": {"A": "Budget shortage", "B": "Underground utility lines", "C": "Extreme weather"}},
                            {"num": 26, "stem": "According to the planner, public transport will be:", "options": {"A": "Completely electrified by 2030", "B": "Made entirely free for students", "C": "Restricted to outer ring roads"}},
                            {"num": 27, "stem": "What advice does she offer to young civil engineers?", "options": {"A": "Focus solely on computer modeling", "B": "Spend time listening to local communities", "C": "Work for multinational corporations first"}},
                            {"num": 28, "stem": "The next city project will focus primarily on:", "options": {"A": "Rooftop solar gardens", "B": "Bicycle highway networks", "C": "Riverbank revitalization"}},
                        ],
                    }
                ],
            },
            {
                "part_number": 6,
                "title": "Part 6: Academic Lecture",
                "instructions": "You will hear a lecture about renewable energy storage. For questions 29-35, complete the notes with ONE WORD ONLY.",
                "blocks": [
                    {
                        "type": "note",
                        "title": "Questions 29–35: Next-Generation Battery Technology",
                        "instructions": "Write NO MORE THAN ONE WORD for each answer.",
                        "rows": [
                            "Traditional lithium-ion systems suffer from high {{ 29 }} risks",
                            "New solid-state electrolytes replace liquid with {{ 30 }} material",
                            "Primary advantage is increased energy {{ 31 }} per cell",
                            "Raw material availability: sodium is much more {{ 32 }} than lithium",
                            "Key industrial challenge remains manufacturing {{ 33 }} at scale",
                            "Target market for early deployment: heavy freight {{ 34 }} transport",
                            "Commercial availability is predicted within five {{ 35 }}",
                        ],
                    }
                ],
            },
        ]

        l_answer_key = {
            "1": "B", "2": "B", "3": "A", "4": "B", "5": "B", "6": "A",
            "7": "B", "8": "B", "9": "B", "10": "B", "11": "A", "12": "C",
            "13": "Zarafshan", "14": "7:30", "15": "camera", "16": "Karimov", "17": "15",
            "18": "B", "19": "C", "20": "A", "21": "E", "22": "F",
            "23": "A", "24": "B", "25": "B", "26": "A", "27": "B", "28": "C",
            "29": "fire", "30": "ceramic", "31": "density", "32": "abundant", "33": "cost", "34": "rail", "35": "years",
        }

        listening_test, _ = ListeningTest.objects.update_or_create(
            slug="cefr-listening-sample-01",
            defaults={
                "title": "CEFR Multi-level Listening Practice 01",
                "exam_type": "cefr",
                "password": "",
                "audio_mode": "single",
                "audio_plays_twice": True,
                "status": ListeningTest.Status.GENERATED,
                "published": True,
                "extracted_data": {
                    "parts": l_parts,
                    "answer_key": l_answer_key,
                },
            },
        )
        l_html = generate_listening_html(listening_test)
        listening_test.generated_html.save("cefr-listening-01.html", ContentFile(l_html.encode("utf-8")), save=True)
        self.stdout.write(self.style.SUCCESS(f"✔ Created CEFR Listening test (35 Qs, 6 parts, audio plays twice)"))

        # 2. CEFR Reading Test (5 sections, 35 questions)
        r_sections = [
            {
                "section_number": 1,
                "title": "Part 1: Signs and Short Notices",
                "instructions": "For questions 1–6, match the notices with their meanings.",
                "text": "Read the notices and statements carefully.",
                "blocks": [
                    {
                        "type": "mcq",
                        "title": "Questions 1–6",
                        "instructions": "Choose the best letter A, B, or C.",
                        "questions": [
                            {"num": 1, "stem": "Notice: 'Quiet study area. Mobile phones must be switched to silent mode.' What does this notice mean?", "options": {"A": "You must not use your phone to make phone calls here.", "B": "You cannot bring mobile devices into this room.", "C": "Phones may only be answered with headphones."}},
                            {"num": 2, "stem": "Notice: 'Staff parking only beyond this point from 8 am to 6 pm.' What does this notice mean?", "options": {"A": "Anyone can park here in the evening.", "B": "Students can park here if they arrive before 8 am.", "C": "The car park is completely closed today."}},
                            {"num": 3, "stem": "Email: 'Please return the library books by Friday to avoid overdue fines.' What is the reader requested to do?", "options": {"A": "Pay the fine before Friday.", "B": "Hand back borrowed items before the weekend.", "C": "Renew their library subscription."}},
                            {"num": 4, "stem": "Sign: 'Emergency exit only. Alarm will sound if pushed.'", "options": {"A": "Use this door during normal hours.", "B": "Only use this door in dangerous situations.", "C": "Push the door to test the alarm."}},
                            {"num": 5, "stem": "Announcement: 'Buy two coffees and receive a fresh pastry for half price.'", "options": {"A": "Pastries are free with any drink.", "B": "You can get a discount on food if you order two coffees.", "C": "Coffee prices are reduced today."}},
                            {"num": 6, "stem": "Notice: 'Please report any unattended baggage immediately to station staff.'", "options": {"A": "Look after your personal belongings.", "B": "Tell staff if you see luggage without an owner.", "C": "Leave your heavy bags at the counter."}},
                        ],
                    }
                ],
            },
            {
                "section_number": 2,
                "title": "Part 2: Heading Matching",
                "instructions": "For questions 7–14, match the paragraphs (A–H) with the most suitable heading.",
                "text": "Seven paragraphs about wildlife conservation initiatives in Central Asia.",
                "blocks": [
                    {
                        "type": "matching",
                        "title": "Questions 7–14: Suitable Headings",
                        "instructions": "Choose the correct heading i–x for each paragraph.",
                        "pool": [
                            {"letter": "i", "text": "Restoring natural wetlands and migratory stops"},
                            {"letter": "ii", "text": "Using satellite tracking to protect snow leopards"},
                            {"letter": "iii", "text": "Community-led eco-tourism replacing poaching"},
                            {"letter": "iv", "text": "Government legislation on national park boundaries"},
                            {"letter": "v", "text": "Agricultural water management reforms"},
                            {"letter": "vi", "text": "Youth education programs in rural schools"},
                            {"letter": "vii", "text": "Breeding programs for endangered raptors"},
                            {"letter": "viii", "text": "Combating illegal wildlife trafficking networks"},
                            {"letter": "ix", "text": "International funding partnerships"},
                            {"letter": "x", "text": "Climate change impact on mountain pastures"},
                        ],
                        "slots": [
                            {"num": 7, "prompt": "Paragraph A"},
                            {"num": 8, "prompt": "Paragraph B"},
                            {"num": 9, "prompt": "Paragraph C"},
                            {"num": 10, "prompt": "Paragraph D"},
                            {"num": 11, "prompt": "Paragraph E"},
                            {"num": 12, "prompt": "Paragraph F"},
                            {"num": 13, "prompt": "Paragraph G"},
                            {"num": 14, "prompt": "Paragraph H"},
                        ],
                    }
                ],
            },
            {
                "section_number": 3,
                "title": "Part 3: Missing Sentences (Gapped Text)",
                "instructions": "For questions 15–20, choose which sentence (A–G) fits each gap in the text.",
                "text": "The Silk Road was not merely a commercial trading route for luxury textiles and spices. It served as a dynamic conduit through which scientific innovations, artistic philosophies, and mathematical breakthroughs traversed continents. In oasis cities like Samarkand and Bukhara, scholars established world-renowned astronomical observatories and libraries.",
                "blocks": [
                    {
                        "type": "matching",
                        "title": "Questions 15–20: Sentence Insertion",
                        "instructions": "Select the sentence from the pool that fits each gap.",
                        "pool": [
                            {"letter": "A", "text": "Paper-making technology was famously introduced to the Islamic world via Samarkand in the 8th century."},
                            {"letter": "B", "text": "These diplomatic embassies frequently exchanged precious astronomical instruments and star charts."},
                            {"letter": "C", "text": "Caravans had to overcome extreme desert dunes and treacherous alpine mountain passes."},
                            {"letter": "D", "text": "Medical compendiums authored here remained standard university textbooks across Europe for centuries."},
                            {"letter": "E", "text": "Local artisans blended Persian, Greek, and Chinese motifs into breathtaking architectural tilework."},
                            {"letter": "F", "text": "Modern archaeological digs continue to reveal buried caravanserai structures along ancient riverbeds."},
                            {"letter": "G", "text": "Monetary exchanges gradually transitioned from bronze coinage to printed certificates of credit."},
                        ],
                        "slots": [
                            {"num": 15, "prompt": "Gap 15 in paragraph 1"},
                            {"num": 16, "prompt": "Gap 16 in paragraph 2"},
                            {"num": 17, "prompt": "Gap 17 in paragraph 3"},
                            {"num": 18, "prompt": "Gap 18 in paragraph 4"},
                            {"num": 19, "prompt": "Gap 19 in paragraph 5"},
                            {"num": 20, "prompt": "Gap 20 in paragraph 6"},
                        ],
                    }
                ],
            },
            {
                "section_number": 4,
                "title": "Part 4: Multiple Choice Reading",
                "instructions": "For questions 21–28, read the text about artificial intelligence in healthcare and choose A, B, C, or D.",
                "text": "The deployment of machine learning algorithms in diagnostic radiology has accelerated dramatically over the past five years. Rather than replacing medical doctors, algorithmic tools function as precision co-pilots, scanning thousands of mammograms and chest tomographies to highlight micro-abnormalities that human eyes might miss during fatigue.",
                "blocks": [
                    {
                        "type": "mcq",
                        "title": "Questions 21–28",
                        "instructions": "Choose the best letter A, B, C, or D.",
                        "questions": [
                            {"num": 21, "stem": "According to the first paragraph, AI tools in hospitals are primarily used to:", "options": {"A": "Replace radiologists in night shifts", "B": "Assist physicians by detecting subtle anomalies", "C": "Prescribe medication automatically", "D": "Reduce hospital administrative staff"}},
                            {"num": 22, "stem": "What is identified as the biggest limitation of deep-learning medical models?", "options": {"A": "They operate too slowly for emergency care", "B": "Lack of high-quality, diverse training datasets", "C": "Excessive electrical power consumption", "D": "Patients consistently refuse algorithmic evaluations"}},
                            {"num": 23, "stem": "The author uses the phrase 'algorithmic co-pilot' to suggest:", "options": {"A": "The machine maintains final authority over diagnoses", "B": "The technology collaborates with rather than supplants human experts", "C": "The system was initially adapted from aviation software", "D": "Doctors require aviation-style simulation training"}},
                            {"num": 24, "stem": "What ethical concern is highlighted in section three?", "options": {"A": "Patent disputes among tech conglomerates", "B": "Data privacy and bias against underrepresented demographic groups", "C": "Rising healthcare insurance premiums", "D": "Over-reliance on foreign computing hardware"}},
                            {"num": 25, "stem": "The clinical trial mentioned in Sweden showed that AI-assisted screening:", "options": {"A": "Nearly halved the workload for double-reading scans", "B": "Produced 30% more false alarms than human doctors", "C": "Cost twice as much as traditional methods", "D": "Was discontinued due to regulatory delays"}},
                            {"num": 26, "stem": "How do developing countries benefit most from tele-radiology AI?", "options": {"A": "By eliminating the need to construct local clinics", "B": "By bridging the shortage of specialized clinical radiologists in remote regions", "C": "Through subsidised smartphone imports", "D": "By outsourcing patient records overseas"}},
                            {"num": 27, "stem": "What is the author's attitude toward fully autonomous diagnostic tools?", "options": {"A": "Aggressively dismissive", "B": "Cautiously optimistic with strict regulatory oversight", "C": "Completely enthusiastic without reservations", "D": "Indifferent"}},
                            {"num": 28, "stem": "Which title best summarizes the entire passage?", "options": {"A": "The End of Human Medicine", "B": "Smarter Diagnosis: The Collaborative Rise of AI in Radiology", "C": "Why Algorithms Fail in Intensive Care", "D": "The High Cost of Hospital Technology"}},
                        ],
                    }
                ],
            },
            {
                "section_number": 5,
                "title": "Part 5: Detailed Text Analysis",
                "instructions": "For questions 29–35, complete the summary below using words from the passage.",
                "text": "Deep sea exploration has undergone a quiet revolution with autonomous underwater vehicles (AUVs) exploring abyssal trenches down to depths exceeding 10,000 meters. The hydrothermal vents discovered in these extreme biospheres host chemosynthetic organisms capable of surviving extreme hydrothermal pressures and sulfide toxicities.",
                "blocks": [
                    {
                        "type": "note",
                        "title": "Questions 29–35: Deep Oceanic Exploration",
                        "instructions": "Write NO MORE THAN ONE WORD for each answer.",
                        "rows": [
                            "Exploration depth achieved by modern vehicles exceeds 10,000 {{ 29 }}",
                            "Chemosynthetic bacteria utilize {{ 30 }} minerals instead of sunlight",
                            "Pressure at trench floor levels is several hundred times atmospheric {{ 31 }}",
                            "Vehicle chassis are reinforced using specialized grade {{ 32 }} alloys",
                            "Acoustic telemetry replaces radio waves for underwater {{ 33 }}",
                            "Scientific interest centers on unique enzyme {{ 34 }} for medicine",
                            "International regulations must prevent uncontrolled seabed {{ 35 }}",
                        ],
                    }
                ],
            },
        ]

        r_answer_key = {
            "1": "A", "2": "A", "3": "B", "4": "B", "5": "B", "6": "B",
            "7": "ii", "8": "iii", "9": "i", "10": "v", "11": "vi", "12": "vii", "13": "viii", "14": "x",
            "15": "A", "16": "D", "17": "E", "18": "C", "19": "B", "20": "F",
            "21": "B", "22": "B", "23": "B", "24": "B", "25": "A", "26": "B", "27": "B", "28": "B",
            "29": "meters", "30": "sulfide", "31": "pressure", "32": "titanium", "33": "communication", "34": "compounds", "35": "mining",
        }

        reading_test, _ = ReadingTest.objects.update_or_create(
            slug="cefr-reading-sample-01",
            defaults={
                "title": "CEFR Multi-level Reading Practice 01",
                "exam_type": "cefr",
                "password": "",
                "duration_minutes": 60,
                "status": ReadingTest.Status.GENERATED,
                "published": True,
                "extracted_data": {
                    "sections": r_sections,
                    "answer_key": r_answer_key,
                },
            },
        )
        r_html = generate_reading_html(reading_test)
        reading_test.generated_html.save("cefr-reading-01.html", ContentFile(r_html.encode("utf-8")), save=True)
        self.stdout.write(self.style.SUCCESS(f"✔ Created CEFR Reading test (35 Qs, 5 parts, 60 mins)"))

        # 3. CEFR Writing Prompt (Task 1 Letter + Task 2 Essay)
        writing_prompt, _ = WritingPrompt.objects.update_or_create(
            title="CEFR Multi-level Writing Practice 01",
            defaults={
                "exam_type": "cefr",
                "published": True,
                "task1_question": (
                    "You recently took part in an intensive language workshop at a local community center, "
                    "but experienced problems with the audio equipment and room scheduling.\n\n"
                    "Write a formal letter to the center director. In your letter:\n"
                    "• Explain which workshop you attended and when;\n"
                    "• Describe the specific difficulties you and other participants experienced;\n"
                    "• Suggest constructive improvements for future courses.\n\n"
                    "Write at least 150 words. You do NOT need to write any postal addresses."
                ),
                "task2_question": (
                    "In recent years, many secondary schools and universities have replaced printed textbooks "
                    "with digital tablets and online resources.\n\n"
                    "Do the advantages of this transition outweigh the disadvantages?\n\n"
                    "Give reasons for your answer and include any relevant examples from your own knowledge "
                    "or experience. Write at least 250 words."
                ),
            },
        )
        self.stdout.write(self.style.SUCCESS("✔ Created CEFR Writing prompt (Letter + Essay)"))

        # 4. CEFR Mock Exam
        mock_exam, _ = MockExam.objects.update_or_create(
            slug="cefr-mock-exam-01",
            defaults={
                "title": "CEFR Multi-level Official Mock 01",
                "exam_type": "cefr",
                "listening_test": listening_test,
                "reading_test": reading_test,
                "writing_prompt": writing_prompt,
                "is_active": True,
                "published": True,
            },
        )
        self.stdout.write(self.style.SUCCESS(f"✔ Created CEFR Mock Exam '{mock_exam.title}'"))
        self.stdout.write(self.style.SUCCESS("\nDone! CEFR Multi-level suite is seeded and ready for local testing."))

