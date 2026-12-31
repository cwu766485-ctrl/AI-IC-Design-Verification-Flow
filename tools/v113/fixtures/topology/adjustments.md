# V1.13 transfer qualification log

The selected temporary directory did not yet exist at intake and was created with mode 0700. The V1.12 source was consulted for its fixture layout and JSON contract. The previous designs were deliberately excluded. The new generator uses only the Python standard library and Icarus, and the qualification runs no repair candidate.

The three deterministic datasets were fixed before compiling or simulating any design. Their directed sequences are different, as are their pseudorandom seed and length settings. Each RTL mutation is tested separately and jointly against the Python model. Source programs and fixture files are covered by the freeze.

Initial setup completed without an access or dependency failure. Managed approval was used for direct Icarus qualification and the existing evaluator's Bubblewrap-isolated simulation. The first independent qualification passed all 54 representation/split combinations and all 9 behavioral pairs. The existing evaluator also qualified all 18 cases using its strict profile. Portable regeneration reproduced all 164 file hashes. There were no post-freeze changes, replacements, stimulus changes or case exclusions.
